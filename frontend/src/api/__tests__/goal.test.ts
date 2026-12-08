/**
 * Contract tests for `api/goal.ts`: the journey's goal read and write, the target revision and the
 * reviewed goal-template catalogue read.
 *
 * Each test proves one behaviour of the seam rather than one function call: that the provenance the
 * goal's own type allows is the only provenance the body carries, that every write presents the
 * session token and the version it read, that `not_covered` is returned as an answer rather than
 * thrown, that a typed refusal keeps the server's code and details, and that a document shorter than
 * the frozen contract is reported as `INTERNAL`. Answers are built from the house envelope builders
 * and every identifier is synthetic, so no test reaches the network or reads a credential.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { failureBody, jsonResponse, successBody } from "../../test/apiStubs";
import rawGenerated from "../generated.d.ts?raw";
import { ApiError } from "../client";
import {
  editGoalTargets,
  getGoal,
  GOAL_ROUTES,
  listGoalTemplates,
  setGoal,
} from "../goal";
import { installFetch, rejectionOf } from "./fixtures/fetchSeam";
import type { FetchSeam } from "./fixtures/fetchSeam";
import {
  ADDED_SKILL_ID,
  CSRF_TOKEN,
  goalDocument,
  goalTarget,
  goalTemplate,
  goalTemplateCatalog,
  goalTemplateTarget,
  JOURNEY_ID,
  REQUIRED_SKILL_ID,
} from "./fixtures/goalLayer";

/** The concrete goal path the seam is expected to address for the fixture journey. */
const GOAL_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/goal`;

/** The concrete target-revision path the seam is expected to address. */
const GOAL_TARGETS_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/goal-targets`;

afterEach(() => {
  vi.unstubAllGlobals();
});

/**
 * Narrows a rejection reason to the typed failure the seam reports.
 * @param reason Rejection reason captured from a failed request.
 * @returns The same value, typed as `ApiError`.
 */
function asApiError(reason: unknown): ApiError {
  if (!(reason instanceof ApiError)) {
    throw new Error(`expected an ApiError, received ${String(reason)}`);
  }
  return reason;
}

describe("the goal read", () => {
  it("reads the journey's goal through its encoded identifier", async () => {
    // Arrange
    const goal = goalDocument();
    let seam: FetchSeam = installFetch(jsonResponse(200, successBody(goal)));

    // Act
    const result = await getGoal(JOURNEY_ID);

    // Assert
    expect(result).toEqual({ kind: "goal", goal });
    expect(seam.requests).toHaveLength(1);
    expect(seam.requestAt(0).url).toBe(GOAL_PATH);
    expect(seam.requestAt(0).method).toBe("GET");
    expect(seam.requestAt(0).headers.get("X-CSRF-Token")).toBeNull();

    seam = installFetch(jsonResponse(200, successBody(goal)));
    await getGoal("journey:a/b");
    expect(seam.requestAt(0).url).toBe("/api/v1/journeys/journey%3Aa%2Fb/goal");
  });

  it("returns the not-covered answer as a value the page renders, not as a failure", async () => {
    // Arrange: ADR-014 §9 makes an uncoverable goal a review request rather than an invention.
    const seen = installFetch(
      jsonResponse(
        200,
        successBody({
          schema_version: 1,
          state: "not_covered",
          reason: "No reviewed template covers this stack yet.",
        }),
      ),
    );

    // Act
    const result = await getGoal(JOURNEY_ID);

    // Assert
    expect(result).toEqual({
      kind: "not_covered",
      reason: "No reviewed template covers this stack yet.",
    });
    expect(seen.requests).toHaveLength(1);
  });

  it("keeps an absent review request null rather than filling one in", async () => {
    // Arrange
    installFetch(jsonResponse(200, successBody({ schema_version: 1, state: "not_covered" })));

    // Act
    const result = await getGoal(JOURNEY_ID);

    // Assert
    expect(result).toEqual({ kind: "not_covered", reason: null });
  });

  it("refuses a document that is neither a goal nor the not-covered answer", async () => {
    // Arrange
    installFetch(
      jsonResponse(
        200,
        successBody({ schema_version: 1, state: "covered", targets: [] }),
      ),
    );

    // Act
    const error = asApiError(await rejectionOf(getGoal(JOURNEY_ID)));

    // Assert
    expect(error.code).toBe("INTERNAL");
    expect(error.message).toBe("The server returned a response this client cannot read.");
  });

  it("reports a journey this session cannot see as the identical not-found refusal", async () => {
    // Arrange
    installFetch(
      jsonResponse(404, failureBody("NOT_FOUND", "The requested record is not available.")),
    );

    // Act
    const error = asApiError(await rejectionOf(getGoal(JOURNEY_ID)));

    // Assert
    expect(error.status).toBe(404);
    expect(error.code).toBe("NOT_FOUND");
  });

  it("refuses a target basis outside the closed provenance vocabulary", async () => {
    // Arrange: only `job_requirement` may be shown as an employer requirement, so a fifth basis is
    // a document this seam cannot label honestly.
    installFetch(
      jsonResponse(
        200,
        successBody({ ...goalDocument(), targets: [{ ...goalTarget(), basis: "employer_said" }] }),
      ),
    );

    // Act
    const error = asApiError(await rejectionOf(getGoal(JOURNEY_ID)));

    // Assert
    expect(error.code).toBe("INTERNAL");
  });
});

describe("the goal write", () => {
  it("posts a role goal with its optional snapshot, the expected version and the session token", async () => {
    // Arrange
    const goal = goalDocument({ version: 3 });
    const seam = installFetch(jsonResponse(200, successBody(goal)));

    // Act
    const result = await setGoal({
      journeyId: JOURNEY_ID,
      goal: {
        type: "role",
        title: "Backend engineer",
        outcome: "Ship one service with tests and a reviewed design note.",
        jobSnapshotRef: "source:0190f413-0000-7000-8000-abcdefabcdef",
      },
      expectedVersion: 2,
      csrfToken: CSRF_TOKEN,
    });

    // Assert
    expect(result).toEqual({ kind: "goal", goal });
    expect(seam.requests).toHaveLength(1);
    expect(seam.requestAt(0).url).toBe(GOAL_PATH);
    expect(seam.requestAt(0).method).toBe("POST");
    expect(seam.requestAt(0).headers.get("Content-Type")).toBe("application/json");
    expect(seam.requestAt(0).headers.get("X-CSRF-Token")).toBe(CSRF_TOKEN);
    expect(seam.requestAt(0).body).toEqual({
      schema_version: 1,
      expected_version: 2,
      type: "role",
      title: "Backend engineer",
      outcome: "Ship one service with tests and a reviewed design note.",
      job_snapshot_ref: "source:0190f413-0000-7000-8000-abcdefabcdef",
    });
  });

  it("posts a template goal with the pinned template pair and no job snapshot", async () => {
    // Arrange: a project goal is built from a reviewed template, never from an employer advert.
    const seam = installFetch(jsonResponse(200, successBody(goalDocument())));

    // Act
    await setGoal({
      journeyId: JOURNEY_ID,
      goal: {
        type: "project",
        title: "Build one small service",
        outcome: "Ship the service with its tests.",
        templateSlug: "backend-service-project",
        templateVersion: 2,
      },
      expectedVersion: null,
      csrfToken: CSRF_TOKEN,
    });

    // Assert
    expect(seam.requestAt(0).body).toEqual({
      schema_version: 1,
      expected_version: null,
      type: "project",
      title: "Build one small service",
      outcome: "Ship the service with its tests.",
      template_slug: "backend-service-project",
      template_version: 2,
    });
    expect(seam.requestAt(0).body).not.toHaveProperty("job_snapshot_ref");
  });

  it("posts a new-stack goal through the same template pair", async () => {
    // Arrange
    const seam = installFetch(jsonResponse(200, successBody(goalDocument())));

    // Act
    await setGoal({
      journeyId: JOURNEY_ID,
      goal: {
        type: "new_stack",
        title: "Work with a typed stack",
        outcome: "Ship one service in the new stack.",
        templateSlug: "typed-stack",
        templateVersion: 1,
      },
      expectedVersion: null,
      csrfToken: CSRF_TOKEN,
    });

    // Assert
    expect(seam.requestAt(0).body).toMatchObject({
      type: "new_stack",
      template_slug: "typed-stack",
      template_version: 1,
    });
  });

  it("returns the not-covered answer when the stated goal cannot be covered", async () => {
    // Arrange
    installFetch(
      jsonResponse(200, successBody({ schema_version: 1, state: "not_covered", reason: null })),
    );

    // Act
    const result = await setGoal({
      journeyId: JOURNEY_ID,
      goal: {
        type: "role",
        title: "Backend engineer",
        outcome: "Ship one service.",
        jobSnapshotRef: null,
      },
      expectedVersion: null,
      csrfToken: CSRF_TOKEN,
    });

    // Assert
    expect(result).toEqual({ kind: "not_covered", reason: null });
  });

  it("keeps both versions of a stale goal write", async () => {
    // Arrange
    installFetch(
      jsonResponse(
        409,
        failureBody(
          "STALE_VERSION",
          "The record changed since it was read; reload the current version and retry.",
          { retryable: true, details: { expected_version: 2, actual_version: 3 } },
        ),
      ),
    );

    // Act
    const error = asApiError(
      await rejectionOf(
        setGoal({
          journeyId: JOURNEY_ID,
          goal: {
            type: "role",
            title: "Backend engineer",
            outcome: "Ship one service.",
            jobSnapshotRef: null,
          },
          expectedVersion: 2,
          csrfToken: CSRF_TOKEN,
        }),
      ),
    );

    // Assert
    expect(error.status).toBe(409);
    expect(error.code).toBe("STALE_VERSION");
    expect(error.details).toEqual({ expected_version: 2, actual_version: 3 });
  });
});

describe("the target revision", () => {
  it("puts the additions, the removals and the expected version with the session token", async () => {
    // Arrange
    const goal = goalDocument({ version: 3 });
    const seam = installFetch(jsonResponse(200, successBody(goal)));

    // Act
    const result = await editGoalTargets({
      journeyId: JOURNEY_ID,
      add: [{ skillId: ADDED_SKILL_ID, learnerAction: "Write the test plan for one service." }],
      remove: [REQUIRED_SKILL_ID],
      expectedVersion: 2,
      csrfToken: CSRF_TOKEN,
    });

    // Assert
    expect(result).toEqual({ kind: "goal", goal });
    expect(seam.requests).toHaveLength(1);
    expect(seam.requestAt(0).url).toBe(GOAL_TARGETS_PATH);
    expect(seam.requestAt(0).method).toBe("PUT");
    expect(seam.requestAt(0).headers.get("X-CSRF-Token")).toBe(CSRF_TOKEN);
    expect(seam.requestAt(0).body).toEqual({
      schema_version: 1,
      expected_version: 2,
      add: [{ skill_id: ADDED_SKILL_ID, learner_action: "Write the test plan for one service." }],
      remove: [REQUIRED_SKILL_ID],
    });
  });

  it("sends no replay key, because the revision asserts the version it replaces", async () => {
    // Arrange
    const seam = installFetch(jsonResponse(200, successBody(goalDocument())));

    // Act
    await editGoalTargets({
      journeyId: JOURNEY_ID,
      add: [],
      remove: [REQUIRED_SKILL_ID],
      expectedVersion: 2,
      csrfToken: CSRF_TOKEN,
    });

    // Assert
    expect(seam.requestAt(0).headers.get("Idempotency-Key")).toBeNull();
  });

  it("surfaces a skill outside the reviewed catalogue as the server's unknown reference", async () => {
    // Arrange
    installFetch(
      jsonResponse(
        422,
        failureBody("UNKNOWN_REFERENCE", "The referenced record does not exist.", {
          details: { field: "add.0.skill_id" },
        }),
      ),
    );

    // Act
    const error = asApiError(
      await rejectionOf(
        editGoalTargets({
          journeyId: JOURNEY_ID,
          add: [{ skillId: "skill:not-in-the-catalogue", learnerAction: null }],
          remove: [],
          expectedVersion: 2,
          csrfToken: CSRF_TOKEN,
        }),
      ),
    );

    // Assert
    expect(error.status).toBe(422);
    expect(error.code).toBe("UNKNOWN_REFERENCE");
  });

  it("reports a revision whose answer carries no record version as unreadable", async () => {
    // Arrange
    const goal = goalDocument();
    installFetch(
      jsonResponse(
        200,
        successBody({
          schema_version: goal.schema_version,
          type: goal.type,
          title: goal.title,
          outcome: goal.outcome,
          job_snapshot_ref: goal.job_snapshot_ref,
          template_slug: goal.template_slug,
          template_version: goal.template_version,
          graph_version: goal.graph_version,
          targets: goal.targets,
        }),
      ),
    );

    // Act
    const error = asApiError(
      await rejectionOf(
        editGoalTargets({
          journeyId: JOURNEY_ID,
          add: [],
          remove: [],
          expectedVersion: 2,
          csrfToken: CSRF_TOKEN,
        }),
      ),
    );

    // Assert
    expect(error.code).toBe("INTERNAL");
    expect(error.status).toBe(200);
  });
});

describe("the reviewed template catalogue read", () => {
  it("reads the templates from their one published route with no write header", async () => {
    // Arrange
    const catalog = goalTemplateCatalog();
    const seam = installFetch(jsonResponse(200, successBody(catalog)));

    // Act
    const result = await listGoalTemplates();

    // Assert
    expect(result).toEqual(catalog);
    expect(seam.requests).toHaveLength(1);
    expect(seam.requestAt(0).url).toBe("/api/v1/goal-templates");
    expect(seam.requestAt(0).method).toBe("GET");
    expect(seam.requestAt(0).headers.get("X-CSRF-Token")).toBeNull();
  });

  it("keeps the canonical targets and rationale of each template", async () => {
    // Arrange
    const catalog = goalTemplateCatalog({
      templates: [
        goalTemplate(),
        goalTemplate({ slug: "typed-stack", type: "new_stack", document_version: 1 }),
      ],
    });
    installFetch(jsonResponse(200, successBody(catalog)));

    // Act
    const result = await listGoalTemplates();

    // Assert
    expect(result.templates.map((template) => template.slug)).toEqual([
      "backend-service-project",
      "typed-stack",
    ]);
    expect(result.templates[0]?.targets[0]?.rationale).toBe(
      "A project of this shape cannot be delivered without it.",
    );
  });

  it("refuses a template whose target carries no rationale", async () => {
    // Arrange: the rationale is the provenance a reviewer checks, so it is required.
    const short = goalTemplateCatalog({
      templates: [
        goalTemplate({ targets: [goalTemplateTarget({ rationale: "" })] }),
      ],
    });
    installFetch(jsonResponse(200, successBody(short)));

    // Act
    const error = asApiError(await rejectionOf(listGoalTemplates()));

    // Assert
    expect(error.code).toBe("INTERNAL");
  });
});

/**
 * Reads every path template the committed generated document publishes.
 *
 * The document is read as text rather than through its types, because the claim under test is about
 * the document as it was generated: a route removed from `openapi.json` and regenerated leaves the
 * `paths` block without it, and this reader then reports it absent. The member lines are the
 * generator's own shape — four spaces, a quoted template and an opening brace — so nothing here
 * restates a route by hand.
 * @returns The published path templates, in the order the document lists them.
 */
function publishedPaths(): readonly string[] {
  const templates: string[] = [];
  for (const line of rawGenerated.split("\n")) {
    const match = /^ {4}"(\/api\/[^"]+)": \{$/.exec(line);
    if (match !== null && match[1] !== undefined) {
      templates.push(match[1]);
    }
  }
  return templates;
}

describe("the routes this module publishes", () => {
  it("names exactly the method-and-path pairs the technical design publishes", () => {
    // Arrange: the rows `docs/roleward-technical-design.md` §5 and I5.10/I5.13 publish, verbatim.
    const published = [
      { method: "GET", path: "/api/v1/journeys/{journey_id}/goal" },
      { method: "POST", path: "/api/v1/journeys/{journey_id}/goal" },
      { method: "PUT", path: "/api/v1/journeys/{journey_id}/goal-targets" },
      { method: "GET", path: "/api/v1/goal-templates" },
    ];

    // Act
    const declared = Object.values(GOAL_ROUTES).map((route) => ({
      method: route.method,
      path: route.path,
    }));

    // Assert: a typo in a path or a method is a failing assertion here, not a 404 at runtime.
    expect(declared).toEqual(published);
    expect(GOAL_ROUTES.read.path).toBe(GOAL_ROUTES.set.path);
  });

  it("addresses only paths the committed generated document publishes", () => {
    // Arrange: each constant is also declared `satisfies keyof paths`, which is the compile-time
    // half of this claim; this is the runtime half, so the document is read as it was generated.
    const generated = publishedPaths();

    // Act
    const declared = Object.values(GOAL_ROUTES).map((route) => route.path);

    // Assert: every path this module calls is one the committed document names.
    for (const path of declared) {
      expect(generated).toContain(path);
    }
  });
});
