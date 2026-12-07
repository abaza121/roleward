/**
 * Contract tests for `api/progress.ts`: the published next-action read, the step-progress fold
 * beside it, and the guarantee that adding the fold left the existing read's behaviour unchanged.
 *
 * The route publishes one document today — `NextActionReport` — and I5.08/I5.10 extend it with the
 * fold the frozen contract defines. Both reads are proved here against the house envelope builders,
 * so the tests state what the seam accepts and refuses rather than what the server will eventually
 * publish. Every identifier is synthetic and no test reaches the network.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { failureBody, jsonResponse, successBody } from "../../test/apiStubs";
import { ApiError } from "../client";
import { getProgress, readJourneyProgress } from "../progress";
import type { NextActionReport } from "../progress";
import { installFetch, rejectionOf } from "./fixtures/fetchSeam";
import type { FetchSeam } from "./fixtures/fetchSeam";
import {
  EVIDENCE_ID,
  JOURNEY_ID,
  progressCheck,
  REQUIRED_SKILL_ID,
  stepProgress,
  TYPED_SKILL_ID,
} from "./fixtures/goalLayer";

/** The concrete progress path the seam is expected to address for the fixture journey. */
const PROGRESS_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/progress`;

/** The next-action report the published route answers with, as I4's page reads it. */
const NEXT_ACTION_REPORT: NextActionReport = {
  schema_version: 1,
  plan_id: "plan:0190f410-0000-7000-8000-abcdefabcdef",
  plan_version: 3,
  watermark: 41,
  next_action: {
    schema_version: 1,
    activity_id: "activity:0190f414-0000-7000-8000-abcdefabcdef",
    title: "Close one covered gap",
    minutes: 45,
    reason: "Its prerequisite is met and no earlier activity is unfinished.",
    objective_ids: ["objective:test-design"],
    evidence_ids: [EVIDENCE_ID],
  },
};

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

describe("the published next-action read", () => {
  it("still reads the recommendation from the one published route", async () => {
    // Arrange
    const seam: FetchSeam = installFetch(jsonResponse(200, successBody(NEXT_ACTION_REPORT)));

    // Act
    const report = await readJourneyProgress({ journeyId: JOURNEY_ID });

    // Assert
    expect(report).toEqual(NEXT_ACTION_REPORT);
    expect(seam.requests).toHaveLength(1);
    expect(seam.requestAt(0).url).toBe(PROGRESS_PATH);
    expect(seam.requestAt(0).method).toBe("GET");
    expect(seam.requestAt(0).headers.get("X-CSRF-Token")).toBeNull();
  });

  it("still appends the plan version the caller pins and nothing else", async () => {
    // Arrange
    const seam = installFetch(jsonResponse(200, successBody(NEXT_ACTION_REPORT)));

    // Act
    await readJourneyProgress({ journeyId: JOURNEY_ID, planVersion: 3 });

    // Assert
    expect(seam.requestAt(0).url).toBe(`${PROGRESS_PATH}?plan_version=3`);
  });

  it("still reads an empty answer as a report rather than as a failure", async () => {
    // Arrange: the route publishes no recommendation rather than inventing one.
    const empty: NextActionReport = {
      schema_version: 1,
      plan_id: NEXT_ACTION_REPORT.plan_id,
      plan_version: 3,
      watermark: 41,
      next_action: null,
    };
    installFetch(jsonResponse(200, successBody(empty)));

    // Act
    const report = await readJourneyProgress({ journeyId: JOURNEY_ID });

    // Assert
    expect(report.next_action).toBeNull();
  });

  it("still reports a report that published no plan identifier as unreadable", async () => {
    // Arrange
    installFetch(
      jsonResponse(
        200,
        successBody({
          schema_version: NEXT_ACTION_REPORT.schema_version,
          plan_version: NEXT_ACTION_REPORT.plan_version,
          watermark: NEXT_ACTION_REPORT.watermark,
          next_action: NEXT_ACTION_REPORT.next_action,
        }),
      ),
    );

    // Act
    const error = asApiError(await rejectionOf(readJourneyProgress({ journeyId: JOURNEY_ID })));

    // Assert
    expect(error.code).toBe("INTERNAL");
    expect(error.status).toBe(200);
  });

  it("still keeps the server code of a report the current watermark refuses", async () => {
    // Arrange
    installFetch(
      jsonResponse(409, failureBody("STALE_VERSION", "The view at this watermark is stale.")),
    );

    // Act
    const error = asApiError(await rejectionOf(readJourneyProgress({ journeyId: JOURNEY_ID })));

    // Assert
    expect(error.status).toBe(409);
    expect(error.code).toBe("STALE_VERSION");
  });
});

describe("the step-progress fold", () => {
  it("reads the fold from the same published route with no write header", async () => {
    // Arrange
    const fold = progressCheck();
    const seam: FetchSeam = installFetch(jsonResponse(200, successBody(fold)));

    // Act
    const result = await getProgress({ journeyId: JOURNEY_ID });

    // Assert
    expect(result).toEqual(fold);
    expect(seam.requests).toHaveLength(1);
    expect(seam.requestAt(0).url).toBe(PROGRESS_PATH);
    expect(seam.requestAt(0).method).toBe("GET");
    expect(seam.requestAt(0).headers.get("X-CSRF-Token")).toBeNull();
    expect(seam.requestAt(0).body).toBeUndefined();
  });

  it("keeps one state per step key with the reason a blocked step states", async () => {
    // Arrange
    installFetch(jsonResponse(200, successBody(progressCheck())));

    // Act
    const fold = await getProgress({ journeyId: JOURNEY_ID });

    // Assert
    expect(fold.steps.map((entry) => [entry.step_key, entry.state])).toEqual([
      [`${TYPED_SKILL_ID}:validate`, "done"],
      [`${REQUIRED_SKILL_ID}:learn`, "blocked"],
    ]);
    expect(fold.steps[1]?.reason).toBe("The plan that schedules this step is not approved yet.");
    expect(fold.next_step).toBe(`${REQUIRED_SKILL_ID}:learn`);
  });

  it("keeps a fold that names no next step as an answer rather than an empty recommendation", async () => {
    // Arrange
    installFetch(
      jsonResponse(200, successBody(progressCheck({ next_step: null, reason: null }))),
    );

    // Act
    const fold = await getProgress({ journeyId: JOURNEY_ID });

    // Assert
    expect(fold.next_step).toBeNull();
    expect(fold.reason).toBeNull();
  });

  it("refuses a step state outside the five published states", async () => {
    // Arrange: a sixth state would be a skill claim the contract does not publish (D-29).
    installFetch(
      jsonResponse(
        200,
        successBody({
          ...progressCheck(),
          steps: [{ ...stepProgress(), state: "mastered" }],
        }),
      ),
    );

    // Act
    const error = asApiError(await rejectionOf(getProgress({ journeyId: JOURNEY_ID })));

    // Assert
    expect(error.code).toBe("INTERNAL");
    expect(error.message).toBe("The server returned a response this client cannot read.");
  });

  it("refuses a fold without a watermark", async () => {
    // Arrange
    const fold = progressCheck();
    installFetch(
      jsonResponse(
        200,
        successBody({
          schema_version: fold.schema_version,
          path_version: fold.path_version,
          goal_version: fold.goal_version,
          steps: fold.steps,
          next_step: fold.next_step,
          reason: fold.reason,
        }),
      ),
    );

    // Act
    const error = asApiError(await rejectionOf(getProgress({ journeyId: JOURNEY_ID })));

    // Assert
    expect(error.code).toBe("INTERNAL");
    expect(error.status).toBe(200);
  });

  it("reports the next-action document as unreadable until the route publishes the fold", async () => {
    // Arrange: the only document the route publishes today is the recommendation, whose members a
    // fold does not carry; the seam refuses it instead of inventing step states (I5.08, I5.10).
    installFetch(jsonResponse(200, successBody(NEXT_ACTION_REPORT)));

    // Act
    const error = asApiError(await rejectionOf(getProgress({ journeyId: JOURNEY_ID })));

    // Assert
    expect(error.code).toBe("INTERNAL");
    expect(error.details).toEqual({});
  });
});

describe("the route this module publishes", () => {
  it("reads exactly one route, unchanged from the one the technical design names", async () => {
    // Arrange
    const seam = installFetch(jsonResponse(200, successBody(progressCheck())));

    // Act
    await getProgress({ journeyId: JOURNEY_ID });

    // Assert: the fold and the recommendation are one route, not a second path invented here.
    expect(seam.requests).toHaveLength(1);
    expect(seam.requestAt(0).url).toBe(PROGRESS_PATH);
  });
});
