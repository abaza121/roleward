/**
 * Contract tests for `api/progress.ts`: the published next-action read.
 *
 * The route publishes one document — `NextActionReport` — and the step-progress fold beside it is
 * published by `GET .../path/progress`, which `api/pathProgress.ts` reads and `pathProgress`'s own
 * tests prove; this card removed the duplicate fold read that asked this route for a document it
 * does not answer with. The tests below state what the next-action read accepts and refuses rather
 * than what the server will eventually publish. Every identifier is synthetic and no test reaches
 * the network.
 */
import { afterEach, describe, expect, it, vi } from "vitest";
import { failureBody, jsonResponse, successBody } from "../../test/apiStubs";
import { ApiError } from "../client";
import { readJourneyProgress } from "../progress";
import type { NextActionReport } from "../progress";
import { installFetch, rejectionOf } from "./fixtures/fetchSeam";
import type { FetchSeam } from "./fixtures/fetchSeam";
import { EVIDENCE_ID, JOURNEY_ID } from "./fixtures/goalLayer";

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
