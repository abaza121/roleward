/**
 * Contract tests for `api/path.ts`: the path read, the read-only change preview and the approval.
 *
 * Each test proves one behaviour of the seam rather than one function call: that the path is
 * returned in its published order with nothing re-ordered or invented, that a preview stores
 * nothing and carries only the versions the learner reviewed, that an approval names those same
 * versions and is never replayed, that `not_covered` is a value rather than a failure, and that a
 * document shorter than the frozen contract is reported as `INTERNAL`. Answers are built from the
 * house envelope builders and every identifier is synthetic, so no test reaches the network.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { failureBody, jsonResponse, successBody } from "../../test/apiStubs";
import rawGenerated from "../generated.d.ts?raw";
import { ApiError } from "../client";
import { applyPathChange, getPath, PATH_ROUTES, previewPathChange } from "../path";
import { installFetch, rejectionOf } from "./fixtures/fetchSeam";
import type { FetchSeam } from "./fixtures/fetchSeam";
import {
  CONTENT_HASH,
  CSRF_TOKEN,
  EVIDENCE_ID,
  JOURNEY_ID,
  pathChangePreview,
  pathStep,
  REQUIRED_SKILL_ID,
  RUBRIC_ID,
  skillPathVersion,
  TYPED_SKILL_ID,
} from "./fixtures/goalLayer";

/** The concrete path the seam is expected to address for the fixture journey. */
const PATH_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/path`;

/** The concrete preview path the seam is expected to address. */
const PREVIEW_PATH = `${PATH_PATH}/preview-change`;

/** The concrete approval path the seam is expected to address. */
const APPLY_PATH = `${PATH_PATH}/apply-change`;

/** The reviewed change both change routes are called with: a shorter week, from a pinned path. */
const REVIEWED_CHANGE = {
  expected_path_version: 3,
  goal_version: 2,
  profile_version: 2,
  availability_minutes: 180,
  note: "Four hours a week is more than I have this month.",
} as const;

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

describe("the path read", () => {
  it("returns the ordered steps and the versions they were derived from", async () => {
    // Arrange
    const path = skillPathVersion();
    const seam: FetchSeam = installFetch(jsonResponse(200, successBody(path)));

    // Act
    const result = await getPath({ journeyId: JOURNEY_ID });

    // Assert: the order is the server's topological order; nothing here sorts or re-keys it.
    expect(result).toEqual({ kind: "path", path });
    expect(result.kind === "path" ? result.path.steps.map((step) => step.step_key) : []).toEqual([
      `${TYPED_SKILL_ID}:validate`,
      `${REQUIRED_SKILL_ID}:learn`,
      `${REQUIRED_SKILL_ID}:assess`,
    ]);
    expect(seam.requests).toHaveLength(1);
    expect(seam.requestAt(0).url).toBe(PATH_PATH);
    expect(seam.requestAt(0).method).toBe("GET");
    expect(seam.requestAt(0).headers.get("X-CSRF-Token")).toBeNull();
    expect(seam.requestAt(0).body).toBeUndefined();
  });

  it("keeps a step with no plan link exactly as it was published", async () => {
    // Arrange: before a plan exists the plan-dependent members are empty, not invented.
    installFetch(jsonResponse(200, successBody(skillPathVersion({ steps: [pathStep()] }))));

    // Act
    const result = await getPath({ journeyId: JOURNEY_ID });

    // Assert
    expect(result.kind === "path" ? result.path.steps[0] : undefined).toMatchObject({
      activity_id: null,
      minutes: null,
      objective_ids: [],
    });
  });

  it("returns the not-covered answer as a value the page renders", async () => {
    // Arrange
    installFetch(
      jsonResponse(
        200,
        successBody({
          schema_version: 1,
          state: "not_covered",
          reason: "A prerequisite cycle was found in the reviewed graph.",
        }),
      ),
    );

    // Act
    const result = await getPath({ journeyId: JOURNEY_ID });

    // Assert
    expect(result).toEqual({
      kind: "not_covered",
      reason: "A prerequisite cycle was found in the reviewed graph.",
    });
  });

  it("refuses a content hash that is not the published SHA-256 grammar", async () => {
    // Arrange: a path is compared to a rebuild by this digest, so a malformed one is unreadable.
    installFetch(
      jsonResponse(200, successBody(skillPathVersion({ content_hash: "not-a-hash" }))),
    );

    // Act
    const error = asApiError(await rejectionOf(getPath({ journeyId: JOURNEY_ID })));

    // Assert
    expect(error.code).toBe("INTERNAL");
    expect(error.message).toBe("The server returned a response this client cannot read.");
  });

  it("refuses a step kind outside the four published kinds instead of guessing an order", async () => {
    // Arrange
    installFetch(
      jsonResponse(
        200,
        successBody({ ...skillPathVersion(), steps: [{ ...pathStep(), kind: "mentor" }] }),
      ),
    );

    // Act
    const error = asApiError(await rejectionOf(getPath({ journeyId: JOURNEY_ID })));

    // Assert
    expect(error.status).toBe(200);
    expect(error.code).toBe("INTERNAL");
  });

  it("reports a journey this session cannot see as the identical not-found refusal", async () => {
    // Arrange
    installFetch(
      jsonResponse(404, failureBody("NOT_FOUND", "The requested record is not available.")),
    );

    // Act
    const error = asApiError(await rejectionOf(getPath({ journeyId: JOURNEY_ID })));

    // Assert
    expect(error.status).toBe(404);
    expect(error.code).toBe("NOT_FOUND");
  });
});

describe("the change preview", () => {
  it("posts the reviewed versions and returns the diff without applying it", async () => {
    // Arrange
    const preview = pathChangePreview();
    const seam: FetchSeam = installFetch(jsonResponse(200, successBody(preview)));

    // Act
    const result = await previewPathChange({
      journeyId: JOURNEY_ID,
      change: REVIEWED_CHANGE,
      csrfToken: CSRF_TOKEN,
    });

    // Assert: the diff is the server's own document, including the negative minute delta.
    expect(result).toEqual(preview);
    expect(seam.requests).toHaveLength(1);
    expect(seam.requestAt(0).url).toBe(PREVIEW_PATH);
    expect(seam.requestAt(0).method).toBe("POST");
    expect(seam.requestAt(0).headers.get("Content-Type")).toBe("application/json");
    expect(seam.requestAt(0).headers.get("X-CSRF-Token")).toBe(CSRF_TOKEN);
    expect(seam.requestAt(0).body).toEqual({ schema_version: 1, ...REVIEWED_CHANGE });
  });

  it("makes exactly one request, so previewing writes nothing and is never replayed", async () => {
    // Arrange: the stub answers once; a second request would reject the whole call.
    const seam = installFetch(jsonResponse(200, successBody(pathChangePreview())));

    // Act
    await previewPathChange({
      journeyId: JOURNEY_ID,
      change: REVIEWED_CHANGE,
      csrfToken: CSRF_TOKEN,
    });

    // Assert
    expect(seam.requests).toHaveLength(1);
    expect(seam.requestAt(0).headers.get("Idempotency-Key")).toBeNull();
  });

  it("keeps the affected evidence and rubric links the change would touch", async () => {
    // Arrange
    installFetch(jsonResponse(200, successBody(pathChangePreview())));

    // Act
    const preview = await previewPathChange({
      journeyId: JOURNEY_ID,
      change: REVIEWED_CHANGE,
      csrfToken: CSRF_TOKEN,
    });

    // Assert
    expect(preview.affected_evidence_ids).toEqual([EVIDENCE_ID]);
    expect(preview.affected_rubric_ids).toEqual([RUBRIC_ID]);
    expect(preview.minutes_delta).toBe(-45);
  });

  it("refuses a preview whose step keys are missing", async () => {
    // Arrange: three of the five diff groups are required lists in the frozen document.
    const preview = pathChangePreview();
    installFetch(
      jsonResponse(
        200,
        successBody({
          schema_version: preview.schema_version,
          expected_path_version: preview.expected_path_version,
          removed: preview.removed,
          reordered: preview.reordered,
          minutes_delta: preview.minutes_delta,
          affected_evidence_ids: preview.affected_evidence_ids,
          affected_rubric_ids: preview.affected_rubric_ids,
        }),
      ),
    );

    // Act
    const error = asApiError(
      await rejectionOf(
        previewPathChange({
          journeyId: JOURNEY_ID,
          change: REVIEWED_CHANGE,
          csrfToken: CSRF_TOKEN,
        }),
      ),
    );

    // Assert
    expect(error.code).toBe("INTERNAL");
    expect(error.status).toBe(200);
  });

  it("keeps both versions of a preview computed from a path that moved on", async () => {
    // Arrange
    installFetch(
      jsonResponse(
        409,
        failureBody(
          "STALE_VERSION",
          "The record changed since it was read; reload the current version and retry.",
          { retryable: true, details: { expected_version: 3, actual_version: 4 } },
        ),
      ),
    );

    // Act
    const error = asApiError(
      await rejectionOf(
        previewPathChange({
          journeyId: JOURNEY_ID,
          change: REVIEWED_CHANGE,
          csrfToken: CSRF_TOKEN,
        }),
      ),
    );

    // Assert
    expect(error.status).toBe(409);
    expect(error.code).toBe("STALE_VERSION");
    expect(error.details).toEqual({ expected_version: 3, actual_version: 4 });
  });
});

describe("the change approval", () => {
  it("posts the same reviewed versions and returns the new path version", async () => {
    // Arrange
    const applied = skillPathVersion({ version: 4 });
    const seam: FetchSeam = installFetch(jsonResponse(200, successBody(applied)));

    // Act
    const result = await applyPathChange({
      journeyId: JOURNEY_ID,
      change: REVIEWED_CHANGE,
      csrfToken: CSRF_TOKEN,
    });

    // Assert
    expect(result).toEqual(applied);
    expect(result.content_hash).toBe(CONTENT_HASH);
    expect(seam.requests).toHaveLength(1);
    expect(seam.requestAt(0).url).toBe(APPLY_PATH);
    expect(seam.requestAt(0).method).toBe("POST");
    expect(seam.requestAt(0).headers.get("X-CSRF-Token")).toBe(CSRF_TOKEN);
    expect(seam.requestAt(0).body).toEqual({ schema_version: 1, ...REVIEWED_CHANGE });
  });

  it("makes exactly one request, so a failed approval is never replayed automatically", async () => {
    // Arrange
    const seam = installFetch(
      jsonResponse(409, failureBody("STALE_VERSION", "The record changed since it was read.")),
    );

    // Act
    const error = asApiError(
      await rejectionOf(
        applyPathChange({
          journeyId: JOURNEY_ID,
          change: REVIEWED_CHANGE,
          csrfToken: CSRF_TOKEN,
        }),
      ),
    );

    // Assert: one attempt was made, the refusal was reported as typed, and nothing was retried.
    expect(error.code).toBe("STALE_VERSION");
    expect(seam.requests).toHaveLength(1);
    expect(seam.requestAt(0).headers.get("Idempotency-Key")).toBeNull();
  });

  it("surfaces a rejected session token as the server's access refusal", async () => {
    // Arrange
    installFetch(
      jsonResponse(403, failureBody("ACCESS_DENIED", "The request was refused.")),
    );

    // Act
    const error = asApiError(
      await rejectionOf(
        applyPathChange({
          journeyId: JOURNEY_ID,
          change: REVIEWED_CHANGE,
          csrfToken: CSRF_TOKEN,
        }),
      ),
    );

    // Assert
    expect(error.status).toBe(403);
    expect(error.code).toBe("ACCESS_DENIED");
  });

  it("reports an approval whose answer is not a path version as unreadable", async () => {
    // Arrange: the approval may have committed, so a caller must not read this as a new version.
    installFetch(jsonResponse(200, successBody({ applied: true })));

    // Act
    const error = asApiError(
      await rejectionOf(
        applyPathChange({
          journeyId: JOURNEY_ID,
          change: REVIEWED_CHANGE,
          csrfToken: CSRF_TOKEN,
        }),
      ),
    );

    // Assert
    expect(error.code).toBe("INTERNAL");
    expect(error.message).toBe("The server returned a response this client cannot read.");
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
    // Arrange: the rows `docs/roleward-technical-design.md` §5 and I5.10 publish, verbatim.
    const published = [
      { method: "GET", path: "/api/v1/journeys/{journey_id}/path" },
      { method: "POST", path: "/api/v1/journeys/{journey_id}/path/preview-change" },
      { method: "POST", path: "/api/v1/journeys/{journey_id}/path/apply-change" },
    ];

    // Act
    const declared = Object.values(PATH_ROUTES).map((route) => ({
      method: route.method,
      path: route.path,
    }));

    // Assert: a typo in a path or a method is a failing assertion here, not a 404 at runtime.
    expect(declared).toEqual(published);
  });

  it("addresses only paths the committed generated document publishes", () => {
    // Arrange: each constant is also declared `satisfies keyof paths`, which is the compile-time
    // half of this claim; this is the runtime half, so the document is read as it was generated.
    const generated = publishedPaths();

    // Act
    const declared = Object.values(PATH_ROUTES).map((route) => route.path);

    // Assert: every path this module calls is one the committed document names.
    for (const path of declared) {
      expect(generated).toContain(path);
    }
  });
});
