import { fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { Goal } from "../../api/goal";
import type { JourneyDetail, JourneySummary } from "../../api/client";
import type { PlanActivitiesDocument, PlanActivityEntry } from "../../api/plans";
import type { NextActionReport } from "../../api/progress";
import {
  failureBody,
  jsonResponse,
  JOURNEY_ID,
  journeyDetail,
  journeySummary,
  metaResponse,
  SESSION_VIEW,
  stubFetch,
  successBody,
} from "../../test/apiStubs";
import type { ApiStub, StubbedRequest } from "../../test/apiStubs";
import { renderRoute } from "../../test/renderRoute";
import styles from "./JourneyForm.module.css";
import { todayIso } from "./journeyConstraints";

/**
 * In-memory journey server shared by the page tests.
 *
 * It answers the three journey routes from one state, so the page sees what a real server would
 * after a commit: a create becomes the detail the next read returns, and a replacement advances the
 * version. A test that needs a refusal installs one answer instead, which keeps the failure body
 * under the test's control rather than hidden in the stub.
 */
type JourneyServer = {
  /** The journey the account has, or `null` before one exists. */
  detail: JourneyDetail | null;
  /** The list entry for the same journey, which carries the declared weekly hours. */
  summary: JourneySummary | null;
  /** Every write the page sent, in order. */
  writes: StubbedRequest[];
  /** Overrides the create answer when a test needs a refusal. */
  createAnswer: (() => Response) | null;
  /** Holds a successful create response so a test can edit while it is pending. */
  createResponseGate?: Promise<void>;
  /** Overrides the replacement answer when a test needs a refusal. */
  patchAnswer: ((request: StubbedRequest) => Response) | null;
  /** Overrides the goal read the start card performs, when a test needs a refused or absent goal. */
  goalAnswer: (() => Response) | null;
  /** Overrides the progress read, when a test needs an approved plan or a failed read. */
  progressAnswer: (() => Response) | null;
  /** Overrides the activities read, when a test needs the plan's own record of an activity. */
  activitiesAnswer: (() => Response) | null;
};

/**
 * Builds the documented "no approved plan" answer of the progress route.
 *
 * The route answers `NOT_FOUND` for a journey with no approved plan version, and the page treats it
 * as its first-start shape rather than as a failure, so it is the default for every journey test.
 * @returns The failure response the route publishes.
 */
function notFoundAnswer(): Response {
  return jsonResponse(404, failureBody("NOT_FOUND", "The requested record is not available."));
}

/**
 * Builds the API stubs for one in-memory journey server.
 * @param server Mutable state the answers read and advance.
 * @returns The stub table for `stubFetch`.
 */
function journeyStubs(server: JourneyServer): ApiStub[] {
  const detailPath = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}`;
  return [
    {
      // The recommendation read. Its default is the documented absence, so a journey with no
      // approved plan keeps exactly the shape it had before this page read progress at all.
      path: `${detailPath}/progress`,
      respond: () => server.progressAnswer?.() ?? notFoundAnswer(),
    },
    {
      // The approved plan's activities, pinned to the version the progress report published.
      path: `${detailPath}/plans/${String(APPROVED_PLAN_VERSION)}/activities`,
      respond: () => server.activitiesAnswer?.() ?? notFoundAnswer(),
    },
    { path: "/api/v1/meta", respond: metaResponse },
    {
      path: "/api/v1/auth/session",
      respond: () => jsonResponse(200, successBody(SESSION_VIEW)),
    },
    {
      // The start card reads the journey's goal kind, which decides whether it is enabled.
      path: `${detailPath}/goal`,
      respond: () => server.goalAnswer?.() ?? jsonResponse(200, successBody(roleGoal())),
    },
    {
      path: "/api/v1/journeys",
      respond: () =>
        jsonResponse(
          200,
          successBody({
            schema_version: 1,
            journeys: server.summary === null ? [] : [server.summary],
          }),
        ),
    },
    {
      path: "/api/v1/journeys",
      method: "POST",
      respond: async (request) => {
        server.writes.push(request);
        if (server.createAnswer !== null) {
          return server.createAnswer();
        }
        const detail = journeyDetail({
          constraints: constraintsOf(request.body),
          hours_per_week: numberMember(request.body, "hours_per_week"),
        });
        server.detail = detail;
        server.summary = summaryOf(detail, numberMember(request.body, "hours_per_week"));
        await server.createResponseGate;
        return jsonResponse(201, successBody(detail));
      },
    },
    {
      path: detailPath,
      method: "PATCH",
      respond: (request) => {
        server.writes.push(request);
        if (server.patchAnswer !== null) {
          return server.patchAnswer(request);
        }
        const current = server.detail;
        if (current === null) {
          return jsonResponse(404, failureBody("NOT_FOUND", "The requested record is not available."));
        }
        const detail = journeyDetail({
          constraints: constraintsOf(request.body),
          hours_per_week: numberMember(request.body, "hours_per_week"),
          version: current.version + 1,
          updated_at: "2026-12-04T10:16:00Z",
        });
        server.detail = detail;
        server.summary = summaryOf(detail, numberMember(request.body, "hours_per_week"));
        return jsonResponse(200, successBody(detail));
      },
    },
    {
      path: detailPath,
      respond: () =>
        server.detail === null
          ? jsonResponse(404, failureBody("NOT_FOUND", "The requested record is not available."))
          : jsonResponse(200, successBody(server.detail)),
    },
  ];
}

/**
 * Reports whether one parsed body is a JSON object.
 * @param value Parsed request body, still untrusted.
 * @returns True when members may be read from the value.
 */
function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

/**
 * Reads one member that must be an object.
 * @param body Parsed request body.
 * @returns The body, typed as an object whose members can be read.
 */
function recordOf(body: unknown): Record<string, unknown> {
  if (!isRecord(body)) {
    throw new Error("the request body was not a JSON object");
  }
  return body;
}

/**
 * Reads one numeric member of a request body.
 * @param body Parsed request body.
 * @param key Member name.
 * @returns The number the request carried.
 */
function numberMember(body: unknown, key: string): number {
  const member = recordOf(body)[key];
  if (typeof member !== "number") {
    throw new Error(`the request body member ${key} was not a number`);
  }
  return member;
}

/**
 * Reads one nullable numeric member of a request body.
 * @param body Parsed request body.
 * @param key Member name.
 * @returns The number, or `null` when the member was null.
 */
function nullableNumberMember(body: unknown, key: string): number | null {
  const member = recordOf(body)[key];
  if (member === null) {
    return null;
  }
  if (typeof member !== "number") {
    throw new Error(`the request body member ${key} was neither a number nor null`);
  }
  return member;
}

/**
 * Reads one nullable string member of a request body.
 * @param body Parsed request body.
 * @param key Member name.
 * @returns The string, or `null` when the member was null.
 */
function nullableStringMember(body: unknown, key: string): string | null {
  const member = recordOf(body)[key];
  if (member === null) {
    return null;
  }
  if (typeof member !== "string") {
    throw new Error(`the request body member ${key} was neither a string nor null`);
  }
  return member;
}

/**
 * Derives the constraints a create or replacement commits from its body.
 *
 * Only the duration horizon is derived here: the deadline arithmetic is the server's, and every page
 * test that creates a journey uses the duration horizon. A deadline body fails loudly instead of
 * being answered with a made-up week count.
 * @param body Parsed request body.
 * @returns The constraints the server would freeze.
 */
function constraintsOf(body: unknown): JourneyDetail["constraints"] {
  const durationWeeks = nullableNumberMember(body, "duration_weeks");
  const targetDate = nullableStringMember(body, "target_date");
  const hoursPerWeek = numberMember(body, "hours_per_week");
  if (durationWeeks === null || targetDate !== null) {
    throw new Error("this stub derives duration-bound journeys only");
  }
  const totalCapMinutes = nullableNumberMember(body, "total_cap_minutes");
  return {
    schema_version: 1,
    mode: "career_transition",
    starts_on: todayIso(new Date()),
    duration_weeks: durationWeeks,
    target_date: null,
    week_capacity_minutes: Array.from(
      { length: durationWeeks },
      () => hoursPerWeek * 60,
    ),
    total_cap_minutes: totalCapMinutes,
  };
}

/**
 * Builds the list summary that reports the same journey.
 * @param detail The committed journey.
 * @param hoursPerWeek Weekly hours the request declared.
 * @returns The list entry.
 */
function summaryOf(detail: JourneyDetail, hoursPerWeek: number): JourneySummary {
  return journeySummary({
    journey_id: detail.journey_id,
    hours_per_week: hoursPerWeek,
    capacity_minutes: detail.constraints.week_capacity_minutes,
    target_date: null,
    updated_at: detail.updated_at,
    version: detail.version,
  });
}

/**
 * Builds the role goal the start card needs to enable its one action.
 *
 * The goal is synthetic and carries no target: this file proves the journey page mounts one start
 * card from the journey it read, and the card's own decisions per goal kind belong to
 * `StartLearning.test.tsx`.
 * @returns The goal document the route publishes.
 */
function roleGoal(): Goal {
  return {
    schema_version: 1,
    type: "role",
    title: "Backend service engineer",
    outcome: "Design, ship and operate one documented HTTP service.",
    job_snapshot_ref: null,
    template_slug: null,
    template_version: null,
    graph_version: "knowledge-graph/v1",
    version: 1,
    targets: [],
  };
}

/**
 * Builds a server with no journey yet.
 * @returns Empty server state.
 */
function emptyServer(): JourneyServer {
  return {
    detail: null,
    summary: null,
    writes: [],
    createAnswer: null,
    patchAnswer: null,
    goalAnswer: null,
    progressAnswer: null,
    activitiesAnswer: null,
  };
}

/** The approved plan version the recommendation fixtures are pinned to. */
const APPROVED_PLAN_VERSION = 2;

/** Identifier of the activity the progress report recommends. */
const RECOMMENDED_ACTIVITY_ID = "activity:01a24276-7a00-7000-8000-000000000001";

/**
 * The exact launch the page must link to for the recommended activity and plan version.
 *
 * Written out rather than read back from the producer, so the assertion pins the address shape a
 * learner actually follows: `?activity=<stored id>&plan=<approved version>`.
 */
const RECOMMENDED_LAUNCH = `/app/journey/notebook?activity=${encodeURIComponent(RECOMMENDED_ACTIVITY_ID)}&plan=${String(APPROVED_PLAN_VERSION)}`;

/**
 * Builds the progress report of an approved plan, recommending one activity.
 * @param overrides Members to replace in the default report.
 * @returns The report the route publishes.
 */
function progressReport(overrides: Partial<NextActionReport> = {}): NextActionReport {
  return {
    schema_version: 1,
    plan_id: "plan:01a24276-7900-7000-8000-000000000001",
    plan_version: APPROVED_PLAN_VERSION,
    watermark: 11,
    next_action: {
      schema_version: 1,
      activity_id: RECOMMENDED_ACTIVITY_ID,
      title: "Review one stored passage before publishing",
      minutes: 50,
      reason: "It is the next schedulable activity for this objective, and it is not completed.",
      objective_ids: [],
      evidence_ids: [],
    },
    ...overrides,
  };
}

/**
 * Builds the approved plan's activities, with the recommendation's rubric frozen for it.
 * @param overrides Members to replace in the recommended activity's entry.
 * @returns The activities document the route publishes for the report's version.
 */
function planActivities(overrides: Partial<PlanActivityEntry> = {}): PlanActivitiesDocument {
  return {
    schema_version: 1,
    plan_id: "plan:01a24276-7900-7000-8000-000000000001",
    plan_version: APPROVED_PLAN_VERSION,
    activities: [
      {
        schema_version: 1,
        activity_id: RECOMMENDED_ACTIVITY_ID,
        week: 1,
        title: "Review one stored passage before publishing",
        activity_type: "exercise",
        objective_ids: [],
        minutes: 50,
        deliverable: "One paragraph that names the passage it rests on.",
        depends_on: [],
        rationale: "It is the next schedulable activity.",
        rubric_id: "rubric:fixture-review",
        rubric_version: "rubric:v3",
        ...overrides,
      },
    ],
  };
}

/**
 * Builds a server holding one saved six-week journey at four hours a week.
 * @returns Server state that is already resumed.
 */
function savedServer(): JourneyServer {
  const detail = journeyDetail();
  return {
    detail,
    summary: summaryOf(detail, 4),
    writes: [],
    createAnswer: null,
    patchAnswer: null,
    goalAnswer: null,
    progressAnswer: null,
    activitiesAnswer: null,
  };
}

/**
 * Installs one in-memory journey server as the page's fetch implementation.
 * @param server Server state the answers read and advance.
 * @returns The same state, for assertions in the test body.
 */
function serve(server: JourneyServer): JourneyServer {
  vi.stubGlobal("fetch", stubFetch(journeyStubs(server)));
  return server;
}

/**
 * Reads one labelled control as an input.
 * @param label Accessible name of the control.
 * @returns The input element.
 */
function input(label: string): HTMLInputElement {
  const element = screen.getByLabelText(label);
  if (!(element instanceof HTMLInputElement)) {
    throw new Error(`${label} is not an input control`);
  }
  return element;
}

/**
 * Reads one radio of the horizon group by its accessible name.
 * @param name Accessible name of the radio.
 * @returns The radio input.
 */
function radio(name: string): HTMLInputElement {
  const element = screen.getByRole("radio", { name });
  if (!(element instanceof HTMLInputElement)) {
    throw new Error(`${name} is not a radio control`);
  }
  return element;
}

/**
 * Reads one labelled control as a select.
 * @param label Accessible name of the control.
 * @returns The select element.
 */
function select(label: string): HTMLSelectElement {
  const element = screen.getByLabelText(label);
  if (!(element instanceof HTMLSelectElement)) {
    throw new Error(`${label} is not a select control`);
  }
  return element;
}

/**
 * Types one value into a labelled control.
 * @param label Accessible name of the control.
 * @param value Text to type.
 */
function typeInto(label: string, value: string): void {
  fireEvent.change(input(label), { target: { value } });
}

/**
 * Waits for the form's writes to reach one count.
 * @param server Server whose writes are observed.
 * @param count Expected number of writes.
 */
async function expectWrites(server: JourneyServer, count: number): Promise<void> {
  await waitFor(() => {
    expect(server.writes).toHaveLength(count);
  }, { timeout: 4000 });
}

/**
 * The one member of Node's file-system module the focus-indicator rule is read with.
 *
 * The module name is held in a variable because the application's `tsconfig` types the browser build
 * only: a literal `import("node:fs")` would need Node's ambient types, which this package
 * deliberately does not install.
 */
const NODE_FILE_SYSTEM = "node:fs";

/**
 * Reads the module stylesheet the form's controls are written to.
 *
 * The file is read from the test process rather than imported, because the focus indicator is a
 * declaration and not a rendered style: jsdom computes no layout and applies no module stylesheet, so
 * the browser leg in `i5-golden.spec.ts` measures the painted ring while this reading proves the rule
 * exists and names the control it applies to.
 * @returns The stylesheet text, or null when the file is not beside this test.
 */
async function readFormStylesheet(): Promise<string | null> {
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
    return reader.readFileSync(`${directory}/JourneyForm.module.css`, "utf8");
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
  // A block comment sits between one rule and the next, so it is stripped first: otherwise a rule's
  // selector would begin with the comment that explains it and no lookup would match.
  const withoutComments = css.replace(/\/\*[\s\S]*?\*\//gu, "");
  return [...withoutComments.matchAll(/([^{}]+)\{([^{}]*)\}/gu)].map((match) => ({
    selector: (match[1] ?? "").trim(),
    body: match[2] ?? "",
  }));
}

/** Identifiers a write must present. */
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("JourneyPage", () => {
  it("shows the defaults for an account with no journey and creates nothing on load", async () => {
    // Arrange
    const server = serve(emptyServer());

    // Act
    renderRoute("/app/journey");
    await screen.findByRole("button", { name: "Create journey" });

    // Assert: today's date, the default mode and horizon, and no invented numbers.
    expect(screen.getByRole("heading", { level: 1, name: "Journey" })).toBeDefined();
    expect(input("Start date").value).toBe(todayIso(new Date()));
    expect(select("Preparation mode").value).toBe("career_transition");
    expect(radio("End after a number of weeks").checked).toBe(true);
    expect(input("Duration (weeks)").value).toBe("");
    expect(input("Hours per week").value).toBe("");
    expect(input("Total study cap (hours, optional)").value).toBe("");
    expect(screen.getByRole("status").textContent).toBe("Not saved yet");
    expect(server.writes).toHaveLength(0);
  });

  it("offers the review page beside the intake link before anything is saved", async () => {
    // Arrange: a signed-in account with no journey, so nothing has been saved yet.
    serve(emptyServer());
    renderRoute("/app/journey");
    await screen.findByRole("button", { name: "Create journey" });

    // Act
    const review = screen.getByRole("link", {
      name: "Review the analysis of your job and experience",
    });
    const intake = screen.getByRole("link", { name: "Add your job and experience" });

    // Assert: a real anchor at the review address, in the same paragraph as the intake link and
    // outside the form, so a keyboard user reaches it with Tab before saving anything.
    expect(review.getAttribute("href")).toBe("/app/journey/review");
    expect(intake.getAttribute("href")).toBe("/app/journey/inputs");
    expect(review.parentElement).toBe(intake.parentElement);
    expect(review.closest("form")).toBeNull();
    review.focus();
    expect(document.activeElement).toBe(review);
  });

  it("creates the journey once with an idempotency key and the session's CSRF token", async () => {
    // Arrange
    const server = serve(emptyServer());
    renderRoute("/app/journey");
    await screen.findByRole("button", { name: "Create journey" });

    // Act
    typeInto("Duration (weeks)", "6");
    typeInto("Hours per week", "4");
    fireEvent.click(screen.getByRole("button", { name: "Create journey" }));

    // Assert: one POST, the documented body, both required headers.
    await expectWrites(server, 1);
    const [create] = server.writes;
    if (create === undefined) {
      throw new Error("the create request was not recorded");
    }
    expect(create.method).toBe("POST");
    expect(create.url).toBe("/api/v1/journeys");
    expect(create.body).toEqual({
      mode: "career_transition",
      starts_on: todayIso(new Date()),
      duration_weeks: 6,
      target_date: null,
      final_week_capacity_minutes: null,
      hours_per_week: 4,
      total_cap_minutes: null,
    });
    expect(create.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(create.headers.get("Idempotency-Key")).toMatch(UUID_PATTERN);
    expect(create.headers.get("Content-Type")).toBe("application/json");

    // The status line reports the version the server committed.
    expect(await screen.findByText(/Saved at \d{2}:\d{2} \(version 1\)/)).toBeDefined();
  });

  it("reopens a newly created journey after navigating away and back", async () => {
    // Arrange
    serve(emptyServer());
    renderRoute("/app/journey");
    await screen.findByRole("button", { name: "Create journey" });
    typeInto("Duration (weeks)", "6");
    typeInto("Hours per week", "4");
    fireEvent.click(screen.getByRole("button", { name: "Create journey" }));
    await screen.findByText(/Saved at .*\(version 1\)/);

    // Act: keep the workspace and its query cache mounted during navigation.
    fireEvent.click(screen.getByRole("link", { name: "Contracts preview" }));
    await screen.findByRole("heading", { name: "Contracts preview" });
    fireEvent.click(screen.getByRole("link", { name: "Journey" }));

    // Assert
    await screen.findByRole("heading", { name: "Journey" });
    expect(screen.queryByRole("button", { name: "Create journey" })).toBeNull();
    expect(input("Duration (weeks)").value).toBe("6");
    expect(input("Hours per week").value).toBe("4");
  });

  it("requires explicit partial final-week capacity and accepts zero minutes", async () => {
    // Arrange: the deadline includes one extra day beyond a full week.
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2026, 11, 4, 12));
    const detail = journeyDetail();
    const server = serve({
      ...emptyServer(),
      createAnswer: () => jsonResponse(201, successBody(journeyDetail({
        final_week_capacity_minutes: 0,
        constraints: {
          ...detail.constraints,
          starts_on: "2026-12-04",
          duration_weeks: null,
          target_date: "2026-12-12",
          week_capacity_minutes: [240, 0],
        },
      }))),
    });
    renderRoute("/app/journey");
    const create = await screen.findByRole("button", { name: "Create journey" });
    fireEvent.click(radio("End on a target date"));
    typeInto("Target date", "2026-12-12");
    typeInto("Hours per week", "4");

    // Act and assert: no write is made until the learner supplies the missing capacity.
    fireEvent.click(create);
    expect(server.writes).toHaveLength(0);
    expect(input("Final week capacity (minutes)").getAttribute("aria-invalid")).toBe("true");

    typeInto("Final week capacity (minutes)", "0");
    fireEvent.click(create);
    await expectWrites(server, 1);
    expect(server.writes[0]?.body).toMatchObject({ final_week_capacity_minutes: 0 });
    await screen.findByText(/Saved at .*\(version 1\)/);
  });

  it("omits partial capacity when the deadline falls on a whole-week boundary", async () => {
    // Arrange: the deadline lands exactly one week after the start.
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date(2026, 11, 4, 12));
    const detail = journeyDetail();
    const server = serve({
      ...emptyServer(),
      createAnswer: () => jsonResponse(201, successBody(journeyDetail({
        constraints: {
          ...detail.constraints,
          starts_on: "2026-12-04",
          duration_weeks: null,
          target_date: "2026-12-11",
          week_capacity_minutes: [240],
        },
      }))),
    });
    renderRoute("/app/journey");
    const create = await screen.findByRole("button", { name: "Create journey" });
    fireEvent.click(radio("End on a target date"));
    typeInto("Target date", "2026-12-11");
    typeInto("Hours per week", "4");

    // Act
    fireEvent.click(create);

    // Assert: the full-week hours supply all capacity and the request needs no partial value.
    expect(screen.queryByLabelText("Final week capacity (minutes)")).toBeNull();
    await expectWrites(server, 1);
    const body = recordOf(server.writes[0]?.body);
    expect(body.target_date).toBe("2026-12-11");
    expect(body.final_week_capacity_minutes ?? null).toBeNull();
    await screen.findByText(/Saved at .*\(version 1\)/);
  });

  it("autosaves an edit made while the initial create response is pending", async () => {
    // Arrange: hold the create response after committing the original values.
    const server = serve(emptyServer());
    let finishCreate: () => void = () => {
      throw new Error("the create response gate was not initialized");
    };
    server.createResponseGate = new Promise<void>((resolve) => {
      finishCreate = resolve;
    });
    renderRoute("/app/journey");
    await screen.findByRole("button", { name: "Create journey" });
    typeInto("Duration (weeks)", "6");
    typeInto("Hours per week", "4");
    fireEvent.click(screen.getByRole("button", { name: "Create journey" }));
    await expectWrites(server, 1);

    // Act: change the weekly hours before the create settles.
    typeInto("Hours per week", "5");
    finishCreate();

    // Assert: the editor kept the later edit and saved it against the created journey.
    await expectWrites(server, 2);
    await screen.findByText(/Saved at .*\(version 2\)/);
    expect(server.summary?.hours_per_week).toBe(5);
    expect(input("Hours per week").value).toBe("5");
  });

  it("resumes the saved journey from the stored constraints, including a partial final week", async () => {
    // Arrange: a deadline-bound journey with a separately approved final-week capacity.
    const detail = journeyDetail({
      version: 3,
      updated_at: "2026-12-04T09:05:00Z",
      hours_per_week: 5,
      final_week_capacity_minutes: 120,
      constraints: {
        schema_version: 1,
        mode: "interview_sprint",
        starts_on: "2026-12-07",
        duration_weeks: null,
        target_date: "2027-01-06",
        week_capacity_minutes: [300, 300, 300, 300, 120],
        total_cap_minutes: 900,
      },
    });
    const server = serve({
      detail,
      summary: journeySummary({
        hours_per_week: 5,
        target_date: "2027-01-06",
        capacity_minutes: [300, 300, 300, 300, 120],
        version: 3,
        updated_at: detail.updated_at,
      }),
      writes: [],
      createAnswer: null,
      patchAnswer: null,
      goalAnswer: null,
      progressAnswer: null,
      activitiesAnswer: null,
    });

    // Act
    renderRoute("/app/journey");
    await screen.findByText(/Resuming your journey/);

    // Assert: every value came from the record, and the derived horizon is reported as server output.
    expect(select("Preparation mode").value).toBe("interview_sprint");
    expect(input("Start date").value).toBe("2026-12-07");
    expect(radio("End on a target date").checked).toBe(true);
    expect(input("Target date").value).toBe("2027-01-06");
    expect(input("Hours per week").value).toBe("5");
    expect(input("Final week capacity (minutes)").value).toBe("120");
    expect(input("Total study cap (hours, optional)").value).toBe("15");
    expect(screen.getByText(/5 study weeks, and the final week is partial/)).toBeDefined();
    expect(screen.getByRole("status").textContent).toMatch(/Saved at \d{2}:\d{2} \(version 3\)/);
    expect(server.writes).toHaveLength(0);
  });

  it("autosaves weekly hours from the same detail version when the list is stale", async () => {
    const saved = savedServer();
    const detail = journeyDetail({
      version: 2,
      hours_per_week: 8,
      constraints: {
        ...journeyDetail().constraints,
        week_capacity_minutes: [480, 480, 480, 480, 480, 480],
      },
    });
    const server = serve({ ...saved, detail });
    renderRoute("/app/journey");
    await screen.findByText(/Resuming your journey/);

    typeInto("Duration (weeks)", "8");

    await expectWrites(server, 1);
    expect(server.writes[0]?.body).toMatchObject({
      duration_weeks: 8,
      expected_version: 2,
      hours_per_week: 8,
    });
  });

  it("autosaves one changed field after the debounce and reports the advanced version", async () => {
    // Arrange
    const server = serve(savedServer());
    renderRoute("/app/journey");
    await screen.findByText(/Resuming your journey/);

    // Act
    typeInto("Hours per week", "5");

    // Assert: exactly one replacement, after the pause, with the version it read.
    await expectWrites(server, 1);
    const [patch] = server.writes;
    if (patch === undefined) {
      throw new Error("the replacement was not recorded");
    }
    expect(patch.method).toBe("PATCH");
    expect(patch.url).toBe(`/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}`);
    expect(recordOf(patch.body).expected_version).toBe(1);
    expect(recordOf(patch.body).hours_per_week).toBe(5);
    expect(patch.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(patch.headers.get("Idempotency-Key")).toMatch(UUID_PATTERN);
    expect(await screen.findByText(/Saved at \d{2}:\d{2} \(version 2\)/)).toBeDefined();
    expect(screen.getByRole("status").textContent).toContain("version 2");
  });

  it("reopens with the autosaved constraints and uses their version for the next edit", async () => {
    // Arrange: change fields supplied by the detail and the list respectively.
    const server = serve(savedServer());
    renderRoute("/app/journey");
    await screen.findByText(/Resuming your journey/);
    typeInto("Duration (weeks)", "8");
    typeInto("Hours per week", "5");
    await expectWrites(server, 1);
    await screen.findByText(/Saved at .*\(version 2\)/);

    // Act: navigate away and back inside the workspace, so the cache stays mounted.
    fireEvent.click(screen.getByRole("link", { name: "Contracts preview" }));
    await screen.findByRole("heading", { name: "Contracts preview" });
    fireEvent.click(screen.getByRole("link", { name: "Journey" }));

    // Assert: the reopened form can immediately build its next write from the saved version.
    await screen.findByText(/Resuming your journey/);
    expect(input("Duration (weeks)").value).toBe("8");
    expect(input("Hours per week").value).toBe("5");
    typeInto("Hours per week", "6");
    await expectWrites(server, 2);
    expect(recordOf(server.writes[1]?.body).expected_version).toBe(2);
  });

  it("keeps the edit and offers a retry when the save fails", async () => {
    // Arrange
    const server = savedServer();
    server.patchAnswer = () =>
      jsonResponse(503, failureBody("PROVIDER_UNAVAILABLE", "The service is unavailable.", { retryable: true }));
    serve(server);
    renderRoute("/app/journey");
    await screen.findByText(/Resuming your journey/);

    // Act
    typeInto("Hours per week", "6");

    // Assert: the status line says the save failed and the server's message is shown.
    expect(await screen.findByText("Save failed")).toBeDefined();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("The service is unavailable.");
    expect(input("Hours per week").value).toBe("6");

    // Act
    server.patchAnswer = null;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));

    // Assert
    await expectWrites(server, 2);
    expect(await screen.findByText(/Saved at \d{2}:\d{2} \(version 2\)/)).toBeDefined();
  });

  it("reuses the idempotency key when the retry follows a dropped connection", async () => {
    // Arrange: the first attempt never reaches the server, so the key it presented may be unknown.
    const server = savedServer();
    server.patchAnswer = () => {
      throw new Error("the connection was reset");
    };
    serve(server);
    renderRoute("/app/journey");
    await screen.findByText(/Resuming your journey/);

    // Act
    typeInto("Hours per week", "5");
    expect(await screen.findByText("Save failed")).toBeDefined();
    expect((await screen.findByRole("alert")).textContent).toContain(
      "The save did not reach the server",
    );

    // Act: the retry of the same payload presents the same key, so a commit would replay.
    server.patchAnswer = null;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));

    // Assert
    await expectWrites(server, 2);
    const first = server.writes[0]?.headers.get("Idempotency-Key");
    const second = server.writes[1]?.headers.get("Idempotency-Key");
    expect(first).toMatch(UUID_PATTERN);
    expect(second).toBe(first);
  });

  it("stops at a stale version, keeps the edits and reloads on request", async () => {
    // Arrange: another writer moved the journey to version 2 while this form was open.
    const server = savedServer();
    const newer = journeyDetail({
      version: 2,
      hours_per_week: 8,
      constraints: {
        schema_version: 1,
        mode: "career_transition",
        starts_on: "2026-12-04",
        duration_weeks: 6,
        target_date: null,
        week_capacity_minutes: [480, 480, 480, 480, 480, 480],
        total_cap_minutes: null,
      },
    });
    server.patchAnswer = () => {
      server.detail = newer;
      server.summary = summaryOf(newer, 8);
      return jsonResponse(
        409,
        failureBody(
          "STALE_VERSION",
          "The record changed since it was read; reload the current version and retry.",
          { retryable: true, details: { expected_version: 1, actual_version: 2 } },
        ),
      );
    };
    serve(server);
    renderRoute("/app/journey");
    await screen.findByText(/Resuming your journey/);

    // Act
    typeInto("Hours per week", "5");

    // Assert: the conflict is announced, the edit survives and autosave has stopped.
    expect(await screen.findByText("This journey changed after you opened it")).toBeDefined();
    expect(input("Hours per week").value).toBe("5");
    expect(screen.getByRole("status").textContent).toBe(
      "Save stopped: the journey changed elsewhere",
    );
    await new Promise((resolve) => {
      setTimeout(resolve, 1200);
    });
    expect(server.writes).toHaveLength(1);

    // Act: the reader chooses the saved version.
    server.patchAnswer = null;
    fireEvent.click(screen.getByRole("button", { name: "Reload the saved journey" }));

    // Assert: the form is prefilled from the reloaded journey and the conflict is gone.
    await waitFor(() => {
      expect(input("Hours per week").value).toBe("8");
    }, { timeout: 4000 });
    expect(screen.queryByText("This journey changed after you opened it")).toBeNull();
    expect(screen.getByRole("status").textContent).toMatch(/version 2/);
  });

  it("loads the existing journey when a create is refused as a policy rejection", async () => {
    // Arrange: the account already has a journey the list did not report yet.
    const server = emptyServer();
    const existing = journeyDetail({
      version: 4,
      hours_per_week: 2,
      constraints: {
        schema_version: 1,
        mode: "career_transition",
        starts_on: "2026-12-04",
        duration_weeks: 10,
        target_date: null,
        week_capacity_minutes: [120, 120, 120, 120, 120, 120, 120, 120, 120, 120],
        total_cap_minutes: null,
      },
    });
    server.createAnswer = () => {
      server.detail = existing;
      server.summary = summaryOf(existing, 2);
      return jsonResponse(
        422,
        failureBody("POLICY_REJECTED", "An active journey already exists for this account."),
      );
    };
    serve(server);
    renderRoute("/app/journey");
    await screen.findByRole("button", { name: "Create journey" });
    typeInto("Duration (weeks)", "6");
    typeInto("Hours per week", "4");

    // Act
    fireEvent.click(screen.getByRole("button", { name: "Create journey" }));

    // Assert: the saved journey is loaded and the reader is told why, not left on a dead form.
    expect(
      await screen.findByText(/An active journey already exists for this account, so the saved one/),
    ).toBeDefined();
    await waitFor(() => {
      expect(input("Duration (weeks)").value).toBe("10");
    }, { timeout: 4000 });
    expect(input("Hours per week").value).toBe("2");
    expect(screen.getByText(/Resuming your journey/)).toBeDefined();
  });

  it("keeps the form and stops autosave when the security token is rejected", async () => {
    // Arrange
    const server = savedServer();
    server.patchAnswer = () =>
      jsonResponse(
        403,
        failureBody("ACCESS_DENIED", "The request could not be verified."),
      );
    serve(server);
    renderRoute("/app/journey");
    await screen.findByText(/Resuming your journey/);

    // Act
    typeInto("Hours per week", "7");

    // Assert: the session is kept, the edit is kept, and the alert asks for a new sign-in.
    expect(await screen.findByText("The request was refused")).toBeDefined();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Sign out and sign in again");
    expect(input("Hours per week").value).toBe("7");
    expect(screen.getByRole("heading", { level: 1, name: "Journey" })).toBeDefined();
    expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  });

  it("explains the expired session and leaves the form when a save is refused with 401", async () => {
    // Arrange
    const server = savedServer();
    server.patchAnswer = () =>
      jsonResponse(401, failureBody("UNAUTHENTICATED", "Authentication is required."));
    serve(server);
    renderRoute("/app/journey");
    await screen.findByText(/Resuming your journey/);

    // Act
    typeInto("Hours per week", "3");

    // Assert
    expect(await screen.findByRole("heading", { level: 1, name: "Sign in" })).toBeDefined();
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Your session expired; sign in again.",
    );
  });

  it("announces every invalid field, focuses the summary and sends nothing", async () => {
    // Arrange
    const server = serve(emptyServer());
    renderRoute("/app/journey");
    await screen.findByRole("button", { name: "Create journey" });

    // Act
    fireEvent.click(screen.getByRole("button", { name: "Create journey" }));

    // Assert: the summary is one alert, focused, with one entry per invalid field.
    const summary = await screen.findByRole("alert");
    expect(document.activeElement).toBe(summary);
    expect(summary.textContent).toContain("Enter the number of study weeks.");
    expect(summary.textContent).toContain("Enter your weekly study hours.");
    const entries = summary.querySelectorAll("a");
    expect(entries).toHaveLength(2);
    expect(input("Duration (weeks)").getAttribute("aria-invalid")).toBe("true");
    expect(input("Hours per week").getAttribute("aria-invalid")).toBe("true");
    const describedBy = input("Hours per week").getAttribute("aria-describedby");
    expect(document.getElementById(describedBy?.split(" ")[1] ?? "")?.textContent).toBe(
      "Enter your weekly study hours.",
    );
    expect(
      server.writes.filter((write) => write.method === "POST"),
    ).toHaveLength(0);
  });

  it("keeps a visible focus indicator on the start date's field for every sub-field", async () => {
    // Arrange: a form with the start date on screen, which is a date input the browser renders as
    // four focusable sub-fields inside one element.
    serve(emptyServer());
    renderRoute("/app/journey");
    await screen.findByRole("button", { name: "Create journey" });
    const date = input("Start date");

    // Assert: the control sits in the field the rule names, and it is the element the rule matches.
    const field = date.parentElement;
    expect(field).not.toBeNull();
    expect(field?.tagName).toBe("DIV");
    expect(field?.className).toBe(styles.field);
    expect(date.className).toBe(styles.input);
    expect(date.getAttribute("type")).toBe("date");

    // Assert: the stylesheet rings that field for `:focus-within`, which is the state every one of
    // the four sub-fields reaches — including the picker stop, where Chromium matches
    // `:focus-visible` false and the shell's own rule therefore paints nothing.
    const css = await readFormStylesheet();
    expect(css).not.toBeNull();
    const blocks = blocksOf(css ?? "");
    const rule = blocks.find((entry) =>
      entry.selector.includes(":has(> .input[type=\"date\"]:focus-within)"),
    );
    expect(rule, "the date field has no :focus-within rule").toBeDefined();
    // The selector is the stylesheet's own `.field` name, which the module hashes into the class the
    // rendered control's wrapper carries; the two are the same rule, so the reading names both.
    expect(rule?.selector).toMatch(/\.field(?=[\s:>])/u);
    expect(rule?.body).toMatch(/outline:\s*2px solid var\(--roleward-focus\)/u);
    expect(rule?.body).toMatch(/outline-offset:\s*2px/u);
    // The ring is painted outside the box, so it adds no layout: no size, padding or margin changes.
    expect(rule?.body).not.toMatch(/(?:^|[;\s])(?:width|height|padding|margin|border):/u);

    // Assert: the target date the horizon's second radio reveals gets the same treatment, so the
    // second date control on the form is not left out of the rule.
    fireEvent.click(radio("End on a target date"));
    const target = input("Target date");
    expect(target.parentElement?.className).toBe(styles.field);
    expect(target.getAttribute("type")).toBe("date");
  });

  it("mounts one start action for the saved journey it already read", async () => {
    // Arrange: a saved journey whose goal read answers with a role goal, so the action is enabled.
    const server = serve(savedServer());
    renderRoute("/app/journey");
    await screen.findByText(/Resuming your journey/);

    // Act
    const start = await screen.findByRole("button", { name: "Start learning" });

    // Assert: one card for the journey this page read, no second journey read, and no write.
    expect(start).toBeDefined();
    expect(screen.getAllByRole("button", { name: "Start learning" })).toHaveLength(1);
    await waitFor(() => {
      expect((start as HTMLButtonElement).disabled).toBe(false);
    }, { timeout: 4000 });
    expect(screen.getByText(/This click is the approval/i)).toBeDefined();
    expect(server.writes).toHaveLength(0);
  });

  it("offers no start action before a journey has been saved", async () => {
    // Arrange: an account with no journey has nothing a starter plan could be planned from.
    serve(emptyServer());

    // Act
    renderRoute("/app/journey");
    await screen.findByRole("button", { name: "Create journey" });

    // Assert
    expect(screen.queryByRole("button", { name: "Start learning" })).toBeNull();
  });

  it("leads a saved journey with an approved plan with the activity and hides the form", async () => {
    // Arrange: the approved plan recommends one activity and schedules it with a frozen rubric.
    const server = serve({
      ...savedServer(),
      progressAnswer: () => jsonResponse(200, successBody(progressReport())),
      activitiesAnswer: () => jsonResponse(200, successBody(planActivities())),
    });

    // Act
    renderRoute("/app/journey");
    const title = await screen.findByRole("heading", {
      level: 2,
      name: "Review one stored passage before publishing",
    });

    // Assert: the journey's own context line, then the activity's planned effort and reason.
    expect(screen.getByText("Career transition · 4 hours per week")).toBeDefined();
    expect(await screen.findByText("50 min planned · Exercise")).toBeDefined();
    expect(
      screen.getByText(
        "It is the next schedulable activity for this objective, and it is not completed.",
      ),
    ).toBeDefined();

    // Assert: the form is closed inside the disclosure, and no approval card is offered.
    const card = title.closest("section");
    const disclosure = screen.getByText("Edit study time").closest("details");
    if (card === null || disclosure === null) {
      throw new Error("the card or its disclosure was not rendered");
    }
    expect(disclosure.open).toBe(false);
    expect(input("Hours per week").closest("details")).toBe(disclosure);
    expect(screen.queryByRole("button", { name: "Start learning" })).toBeNull();
    expect(server.writes).toHaveLength(0);

    // Assert: the reading order is the page title, the card, then the disclosure.
    const heading = screen.getByRole("heading", { level: 1, name: "Journey" });
    expect(heading.compareDocumentPosition(card) & Node.DOCUMENT_POSITION_FOLLOWING).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
    expect(card.compareDocumentPosition(disclosure) & Node.DOCUMENT_POSITION_FOLLOWING).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
  });

  it("opens the availability form from Edit study time and still saves", async () => {
    // Arrange: a saved journey whose approved plan puts the form behind the disclosure.
    const server = serve({
      ...savedServer(),
      progressAnswer: () => jsonResponse(200, successBody(progressReport())),
      activitiesAnswer: () => jsonResponse(200, successBody(planActivities())),
    });
    renderRoute("/app/journey");
    await screen.findByRole("heading", {
      level: 2,
      name: "Review one stored passage before publishing",
    });
    const summary = screen.getByText("Edit study time");
    const disclosure = summary.closest("details");
    if (disclosure === null) {
      throw new Error("the availability form is not inside a disclosure");
    }

    // Act: the disclosure opens from its summary, and the form inside it saves as it always did.
    fireEvent.click(summary);
    expect(disclosure.open).toBe(true);
    // Opening takes focus to the form's first control, so the reader lands where the work is.
    await waitFor(() => {
      expect(document.activeElement?.closest("form")).not.toBeNull();
    });
    typeInto("Hours per week", "5");

    // Assert: one replacement from the version the form read, and the reported new version.
    await expectWrites(server, 1);
    expect(recordOf(server.writes[0]?.body).hours_per_week).toBe(5);
    expect(await screen.findByText(/Saved at \d{2}:\d{2} \(version 2\)/)).toBeDefined();
  });

  it("keeps the start card and the form for a journey without an approved plan", async () => {
    // Arrange: the progress read answers the documented `NOT_FOUND` a journey with no plan returns.
    serve(savedServer());

    // Act
    renderRoute("/app/journey");

    // Assert: the first-start shape is unchanged — the approval sentence, then the form itself.
    expect(await screen.findByRole("button", { name: "Start learning" })).toBeDefined();
    expect(screen.getByText(/This click is the approval/i)).toBeDefined();
    expect(input("Hours per week").value).toBe("4");
    expect(input("Hours per week").closest("details")).toBeNull();
    expect(screen.queryByText("Edit study time")).toBeNull();
    expect(screen.queryByText("Next activity")).toBeNull();
  });

  it("keeps the form and offers a retry when the progress read fails, without the start card", async () => {
    // Arrange: the progress route reports a retryable failure with a typed code.
    const server = serve({
      ...savedServer(),
      progressAnswer: () =>
        jsonResponse(
          503,
          failureBody("PROVIDER_UNAVAILABLE", "The service is unavailable.", { retryable: true }),
        ),
    });
    renderRoute("/app/journey");

    // Assert: the panel names the failure and its code, and the form is still usable.
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Your next activity could not be loaded");
    expect(alert.querySelector("code")?.textContent).toBe("PROVIDER_UNAVAILABLE");
    expect(input("Hours per week").value).toBe("4");

    // Assert: the page cannot prove that no plan exists, so it offers no approval and no card.
    expect(screen.queryByRole("button", { name: "Start learning" })).toBeNull();
    expect(screen.queryByText("Edit study time")).toBeNull();

    // Act: the read is repeated once the service answers again.
    server.progressAnswer = notFoundAnswer;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));

    // Assert: the panel is gone and the first-start card states the approval it read.
    expect(await screen.findByRole("button", { name: "Start learning" })).toBeDefined();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("names the recommended activity and the plan version in the launch link", async () => {
    // Arrange: the plan schedules the recommended activity with a frozen rubric.
    serve({
      ...savedServer(),
      progressAnswer: () => jsonResponse(200, successBody(progressReport())),
      activitiesAnswer: () => jsonResponse(200, successBody(planActivities())),
    });

    // Act
    renderRoute("/app/journey");
    const launch = await screen.findByRole("link", { name: "Continue learning" });
    const href = launch.getAttribute("href") ?? "";

    // Assert: the producer's address, carrying the report's activity and its own plan version.
    expect(href).toBe(RECOMMENDED_LAUNCH);
    const parsed = new URL(href, "https://roleward.test");
    expect(parsed.pathname).toBe("/app/journey/notebook");
    expect(parsed.searchParams.get("activity")).toBe(RECOMMENDED_ACTIVITY_ID);
    expect(parsed.searchParams.get("plan")).toBe(String(progressReport().plan_version));
    expect(parsed.searchParams.get("plan")).toBe(String(APPROVED_PLAN_VERSION));
  });
});
