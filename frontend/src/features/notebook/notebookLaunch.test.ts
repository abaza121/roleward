/*
 * Tests of the one parser and the one producer a Notebook launch goes through.
 *
 * The table is the settled contract's own row list: every absent, valid, incomplete and malformed
 * outcome the address can produce. The producer is proved by a round trip, so a path this module
 * writes parses back to the same intent and nothing in between rewrites the values.
 */
import { describe, expect, it } from "vitest";
import { notebookLaunchPath, parseNotebookLaunch } from "./notebookLaunch";
import type { LaunchParse } from "./notebookLaunch";

/** One row of the settled parse table. */
type Row = {
  /** Query string as an address would carry it; the leading `?` is accepted by `URLSearchParams`. */
  readonly query: string;
  /** The outcome that query produces. */
  readonly expected: LaunchParse;
};

/** The valid outcome for one activity and version, so the table states only what differs. */
function valid(activityId: string, planVersion: number): LaunchParse {
  return { kind: "valid", intent: { activityId, planVersion } };
}

/** Every row of the settled table, in its own order. */
const ROWS: readonly Row[] = [
  { query: "", expected: { kind: "absent" } },
  { query: "?note=1", expected: { kind: "absent" } },
  { query: "?activity=activity:a1&plan=2", expected: valid("activity:a1", 2) },
  { query: "?activity=activity%3Aa1&plan=2", expected: valid("activity:a1", 2) },
  { query: "?activity=activity:a1&plan=02", expected: valid("activity:a1", 2) },
  { query: "?activity=activity:a1&plan=2&from=journey", expected: valid("activity:a1", 2) },
  { query: "?activity=activity:a1", expected: { kind: "incomplete", missing: "plan" } },
  { query: "?plan=2", expected: { kind: "incomplete", missing: "activity" } },
  { query: "?activity=&plan=2", expected: { kind: "malformed", parameter: "activity" } },
  { query: "?activity=activity:&plan=2", expected: { kind: "malformed", parameter: "activity" } },
  { query: "?activity=lesson:1&plan=2", expected: { kind: "malformed", parameter: "activity" } },
  { query: "?activity=activity:a1&plan=", expected: { kind: "malformed", parameter: "plan" } },
  { query: "?activity=activity:a1&plan=%202", expected: { kind: "malformed", parameter: "plan" } },
  { query: "?activity=activity:a1&plan=2.0", expected: { kind: "malformed", parameter: "plan" } },
  // A literal `+` in a query decodes to a space, so this is the table's whitespace row.
  { query: "?activity=activity:a1&plan=+2", expected: { kind: "malformed", parameter: "plan" } },
  { query: "?activity=activity:a1&plan=0", expected: { kind: "malformed", parameter: "plan" } },
  {
    query: "?activity=activity:a1&plan=2&activity=activity:b2",
    expected: { kind: "malformed", parameter: "activity" },
  },
];

describe("parseNotebookLaunch", () => {
  it("parses every absent, valid, incomplete and malformed row in the settled table", () => {
    for (const row of ROWS) {
      // The pair is compared as one value so a failure names the query that produced it.
      expect({ query: row.query, parse: parseNotebookLaunch(new URLSearchParams(row.query)) }).toEqual(
        { query: row.query, parse: row.expected },
      );
    }
  });

  it("rejects repeated, empty and prefix-only activity parameters", () => {
    // A second occurrence is refused rather than dropped: the first value is not a complete answer.
    expect(
      parseNotebookLaunch(
        new URLSearchParams("?activity=activity:a1&plan=2&activity=activity:a1"),
      ),
    ).toEqual({ kind: "malformed", parameter: "activity" });
    // A stated but empty value is malformed, not absent and not incomplete.
    expect(parseNotebookLaunch(new URLSearchParams("?activity="))).toEqual({
      kind: "malformed",
      parameter: "activity",
    });
    // A prefix with nothing after it names no activity, so it cannot be read as "missing" later.
    expect(parseNotebookLaunch(new URLSearchParams("?activity=activity:&plan=2"))).toEqual({
      kind: "malformed",
      parameter: "activity",
    });
  });

  it("keeps a plan version with leading zeros numeric", () => {
    expect(parseNotebookLaunch(new URLSearchParams("?activity=activity:a1&plan=0002"))).toEqual(
      valid("activity:a1", 2),
    );
    // Zero is not a version however it is spelled, so the same rule refuses it.
    expect(parseNotebookLaunch(new URLSearchParams("?activity=activity:a1&plan=00"))).toEqual({
      kind: "malformed",
      parameter: "plan",
    });
  });

  it("round-trips a produced path back to the same intent", () => {
    const intent = {
      activityId: "activity:01a5b0c0-4000-7000-8000-000000000001",
      planVersion: 2,
    };

    const path = notebookLaunchPath(intent.activityId, intent.planVersion);

    // The path is the in-app route and its colon is written encoded, not concatenated raw.
    expect(path).toBe(
      "/app/journey/notebook?activity=activity%3A01a5b0c0-4000-7000-8000-000000000001&plan=2",
    );
    const query = path.slice(path.indexOf("?") + 1);
    expect(parseNotebookLaunch(new URLSearchParams(query))).toEqual({ kind: "valid", intent });
  });
});
