import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { JourneyDeletionReceipt, SourceDeletionReceipt } from "../../api/journeyData";
import { AppProviders } from "../../app/providers";
import {
  JOURNEY_ID,
  failureBody,
  journeyDetail,
  journeySummary,
  jsonResponse,
  sessionResponse,
  stubFetch,
  successBody,
} from "../../test/apiStubs";
import type { ApiStub, StubbedRequest } from "../../test/apiStubs";
import { SessionProvider } from "../auth/SessionProvider";
import { JourneyData } from "./JourneyData";

/**
 * Component tests for the journey data danger zone.
 *
 * Every value is synthetic: the title and source are invented, the identifiers are UUIDv7 values,
 * and the receipts describe an invented journey with invented counts. The stubs answer the journey,
 * source-list and deletion routes in the envelopes the contract publishes, so an assertion is about
 * the region's behaviour rather than about a hand-built document that drifted from the contract.
 *
 * The five tests are the card's acceptance: what the danger zone says is removed and what survives,
 * that the typed confirmation gates the destructive action, that the expected version travels and a
 * stale refusal keeps the dialog without a second request, that a source can be deleted with its own
 * confirmation and version, and that the pending, error and complete states are announced.
 */

/** The journey list the region reads first, to learn which journey it is about. */
const JOURNEYS_PATH = "/api/v1/journeys";

/**
 * The journey identifier as it appears in a request URL.
 *
 * Every client module substitutes a path parameter with `encodeURIComponent`, so a stubbed route
 * has to carry the encoded form; the raw `journey:<uuid7>` would only match a request the client
 * never sends.
 */
const ENCODED_JOURNEY = encodeURIComponent(JOURNEY_ID);

/** The one journey's own detail read. */
const JOURNEY_PATH = `${JOURNEYS_PATH}/${ENCODED_JOURNEY}`;

/** The journey's metadata-only source list. */
const SOURCES_PATH = `${JOURNEYS_PATH}/${ENCODED_JOURNEY}/inputs`;

/** The journey deletion route. */
const DELETE_JOURNEY_PATH = JOURNEY_PATH;

/** The provisional source deletion path, mirroring the client constant. */
const SOURCE_ID = "source:01a24276-7600-71e9-a083-f932b7e2d630";
const DELETE_SOURCE_PATH = `${JOURNEYS_PATH}/${ENCODED_JOURNEY}/sources/${encodeURIComponent(SOURCE_ID)}`;

/** Label of the control that opens the journey confirmation step. */
const OPEN_JOURNEY_LABEL = "Open the journey deletion confirmation";

/** Label of the journey's typed confirmation field. */
const CONFIRM_JOURNEY_LABEL = "Type the journey title to confirm";

/** Label of the one destructive journey action. */
const DELETE_JOURNEY_LABEL = "Delete this journey and its derived data";

/** Label of one source's confirmation field. */
const CONFIRM_SOURCE_LABEL = "Type delete this source to confirm";

/** Label of one source's destructive action. */
const DELETE_SOURCE_LABEL = "Delete this source";

/** The journey receipt a successful synthetic deletion returns, with a zero row kept visible. */
const JOURNEY_RECEIPT: JourneyDeletionReceipt = {
  schema_version: 1,
  target: "journey",
  journey_id: JOURNEY_ID,
  counts: [
    { schema_version: 1, table: "journeys", rows: 1 },
    { schema_version: 1, table: "goals", rows: 2 },
    { schema_version: 1, table: "skill_profiles", rows: 0 },
  ],
  deleted_at: "2026-12-11T10:15:00Z",
  receipt_hash: "1f7c4d1e8b7a6053c4d2e10f9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d3e2f1a0b",
};

/** The source receipt a successful synthetic deletion returns. */
const SOURCE_RECEIPT: SourceDeletionReceipt = {
  schema_version: 1,
  source_id: SOURCE_ID,
  removed_passages: 3,
  removed_records: 1,
  citations_available: false,
};

/** The requests the region sent in one test, newest last. */
let requests: StubbedRequest[] = [];

/**
 * Builds the success envelope a journey deletion answers with.
 * @param receipt Receipt the transaction wrote.
 * @returns The enveloped journey deletion document.
 */
function journeyDeletionEnvelope(receipt: JourneyDeletionReceipt): unknown {
  return {
    schema_version: 1,
    status: "complete",
    operation: "delete_journey",
    run_id: "run:01a24276-7600-71e9-a083-f932b7e2d625",
    journey_id: JOURNEY_ID,
    result: receipt,
  };
}

/**
 * Builds the success envelope a source deletion answers with.
 * @param receipt Receipt the transaction wrote.
 * @returns The enveloped source deletion document.
 */
function sourceDeletionEnvelope(receipt: SourceDeletionReceipt): unknown {
  return {
    schema_version: 1,
    status: "complete",
    operation: "delete_source",
    run_id: "run:01a24276-7600-71e9-a083-f932b7e2d626",
    source_id: SOURCE_ID,
    result: receipt,
  };
}

/**
 * Builds the journey list response the region reads.
 * @param version Journey version the summary reports.
 * @returns The enveloped list response.
 */
function journeysResponse(version: number): Response {
  return jsonResponse(200, successBody({ schema_version: 1, journeys: [journeySummary({ version })] }));
}

/**
 * Builds the journey detail response the region reads.
 * @param version Journey version the detail reports.
 * @returns The enveloped detail response.
 */
function journeyResponse(version: number): Response {
  const detail = journeyDetail({ version });
  return jsonResponse(200, {
    schema_version: 1,
    status: "complete",
    result: detail,
  });
}

/**
 * Builds the metadata-only source list response the region reads.
 * @returns The enveloped list response carrying one synthetic source.
 */
function sourcesResponse(): Response {
  return jsonResponse(
    200,
    successBody({
      schema_version: 1,
      inputs: [
        {
          input_id: SOURCE_ID,
          version: 1,
          kind: "job_text",
          title: "Synthetic job advert",
          publisher: null,
          applicability: "the job this journey targets",
          visibility: "journey_private",
          content_hash: "a".repeat(64),
          byte_count: 480,
          created_at: "2026-12-05T09:00:00Z",
        },
      ],
    }),
  );
}

/**
 * Installs the fetch stub and clears the shared request log.
 *
 * The session answer is a default appended after the test's own table, so a test that wants a
 * sessionless page supplies its own answer for that path.
 * @param stubs Answers the test describes, matched before the default session answer.
 */
function install(stubs: readonly ApiStub[]): void {
  requests = [];
  const answers: readonly ApiStub[] = [
    ...stubs,
    { path: "/api/v1/auth/session", respond: () => sessionResponse() },
  ];
  vi.stubGlobal(
    "fetch",
    stubFetch(
      answers.map((stub) => ({
        ...stub,
        respond: (request: StubbedRequest) => {
          requests.push(request);
          return stub.respond(request);
        },
      })),
    ),
  );
}

/**
 * Mounts the region inside the shell's providers with one stubbed fetch table.
 * @param stubs Answers the test describes; the reads every render performs are appended.
 */
function renderRegion(stubs: readonly ApiStub[]): void {
  install([
    { path: JOURNEYS_PATH, respond: () => journeysResponse(4) },
    { path: JOURNEY_PATH, respond: () => journeyResponse(4) },
    { path: SOURCES_PATH, respond: () => sourcesResponse() },
    ...stubs,
  ]);
  render(
    <AppProviders>
      <SessionProvider>
        <JourneyData />
      </SessionProvider>
    </AppProviders>,
  );
}

/** The region's own element. */
function region(): HTMLElement {
  return screen.getByRole("region", { name: "Delete a journey or a source" });
}

/** The region's whole rendered text. */
function regionText(): string {
  return region().textContent ?? "";
}

/** Every journey deletion request the region sent. */
function journeyDeletions(): StubbedRequest[] {
  return requests.filter(
    (request) => request.method === "DELETE" && request.url === DELETE_JOURNEY_PATH,
  );
}

/** Every source deletion request the region sent. */
function sourceDeletions(): StubbedRequest[] {
  return requests.filter((request) => request.method === "DELETE" && request.url === DELETE_SOURCE_PATH);
}

/**
 * Waits for the journey metadata to render, then opens the journey confirmation.
 * @returns Nothing; the step is open when this resolves.
 */
async function openJourneyConfirmation(): Promise<void> {
  fireEvent.click(await screen.findByRole<HTMLButtonElement>("button", { name: OPEN_JOURNEY_LABEL }));
  await screen.findByLabelText(CONFIRM_JOURNEY_LABEL);
}

/**
 * Types one value into the journey confirmation field.
 * @param value Exact or near-match text the reader would type.
 */
function typeJourney(value: string): void {
  fireEvent.change(screen.getByLabelText<HTMLInputElement>(CONFIRM_JOURNEY_LABEL), {
    target: { value },
  });
}

beforeEach(() => {
  requests = [];
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("JourneyData", () => {
  it("names what is removed and what survives before anything is sent", async () => {
    // Arrange
    renderRegion([]);
    await screen.findByRole("button", { name: OPEN_JOURNEY_LABEL });

    // Act
    const text = regionText();
    const headings = within(region()).getAllByRole("heading");

    // Assert: the policy names the goal, path and evidence as removed and the profile as kept.
    expect(headings.length).toBeGreaterThan(0);
    expect(within(region()).getByRole("heading", { level: 2 })).toBeDefined();
    expect(text).toContain("removes the journey itself and everything derived from it");
    expect(text).toContain("its goal");
    expect(text).toContain("its learning path");
    expect(text).toContain("evidence");
    expect(text).toContain("Your skill profile survives");
    expect(text).toContain("only deleting your account removes it");
    expect(text).toContain("Nothing here counts your stored data");
    expect(journeyDeletions()).toHaveLength(0);
    expect(sourceDeletions()).toHaveLength(0);
  });

  it("requires the typed confirmation before the journey deletion can be sent", async () => {
    // Arrange
    renderRegion([
      {
        path: DELETE_JOURNEY_PATH,
        method: "DELETE",
        respond: () => jsonResponse(200, journeyDeletionEnvelope(JOURNEY_RECEIPT)),
      },
    ]);
    await openJourneyConfirmation();
    const action = screen.getByRole<HTMLButtonElement>("button", {
      name: DELETE_JOURNEY_LABEL,
    });

    // Act / Assert: nothing typed, a near match, and the wrong case are all refused locally.
    expect(action.disabled).toBe(true);
    typeJourney("Career");
    expect(action.disabled).toBe(true);
    typeJourney("career transition");
    expect(action.disabled).toBe(true);
    expect(journeyDeletions()).toHaveLength(0);

    // The exact title enables the one action, which then sends exactly one request.
    typeJourney("Career transition");
    expect(action.disabled).toBe(false);
    fireEvent.click(action);
    await waitFor(() => {
      expect(regionText()).toContain("The journey was deleted");
    });
    expect(journeyDeletions()).toHaveLength(1);
  });

  it("sends the expected version and keeps the dialog when the server refuses it as stale", async () => {
    // Arrange: the read reported version 4 and the server holds version 5.
    renderRegion([
      {
        path: DELETE_JOURNEY_PATH,
        method: "DELETE",
        respond: () =>
          jsonResponse(
            409,
            failureBody("STALE_VERSION", "the journey changed since the version this request states.", {
              retryable: true,
              details: { expected_version: 4, actual_version: 5 },
            }),
          ),
      },
    ]);

    // Act
    await openJourneyConfirmation();
    typeJourney("Career transition");
    fireEvent.click(screen.getByRole<HTMLButtonElement>("button", { name: DELETE_JOURNEY_LABEL }));

    // Assert: one request carrying version 4, the refusal announced, and the dialog still open.
    await waitFor(() => {
      expect(regionText()).toContain("stale version");
    });
    const sent = journeyDeletions();
    expect(sent).toHaveLength(1);
    expect(sent[0]?.headers.get("X-CSRF-Token")).toBe("csrf-synthetic-token");
    expect(sent[0]?.body).toMatchObject({
      confirmed: true,
      expected_version: 4,
      schema_version: 1,
    });
    expect(regionText()).toContain("STALE_VERSION");
    expect(regionText()).toContain("The server holds version");
    expect(regionText()).toContain("5");
    // No second request is sent, and the typed confirmation stays where it was.
    expect(journeyDeletions()).toHaveLength(1);
    expect(screen.getByLabelText<HTMLInputElement>(CONFIRM_JOURNEY_LABEL).value).toBe(
      "Career transition",
    );
  });

  it("deletes one source with its own confirmation and version", async () => {
    // Arrange
    renderRegion([
      {
        path: DELETE_SOURCE_PATH,
        method: "DELETE",
        respond: () => jsonResponse(200, sourceDeletionEnvelope(SOURCE_RECEIPT)),
      },
    ]);
    const sourceRow = await screen.findByText("Synthetic job advert");

    // Act: open the source confirmation and type the fixed phrase.
    fireEvent.click(within(sourceRow.closest("li") as HTMLElement).getByRole("button", { name: "Delete source" }));
    const field = await screen.findByLabelText<HTMLInputElement>(CONFIRM_SOURCE_LABEL);
    const action = screen.getByRole<HTMLButtonElement>("button", { name: DELETE_SOURCE_LABEL });
    expect(action.disabled).toBe(true);
    fireEvent.change(field, { target: { value: "delete this source" } });
    expect(action.disabled).toBe(false);
    fireEvent.click(action);

    // Assert: one request with the source's own version, and the citation stated unavailable.
    await waitFor(() => {
      expect(regionText()).toContain("was deleted");
    });
    const sent = sourceDeletions();
    expect(sent).toHaveLength(1);
    expect(sent[0]?.headers.get("X-CSRF-Token")).toBe("csrf-synthetic-token");
    expect(sent[0]?.body).toMatchObject({ confirmed: true, expected_version: 1 });
    expect(regionText()).toContain("no longer available");
    expect(regionText()).toContain("Passages removed:");
  });

  it("shows and announces the pending, error and complete states", async () => {
    // Arrange: a response the test releases by hand, so the pending state is observable.
    let release: (() => void) | undefined;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    renderRegion([
      {
        path: DELETE_JOURNEY_PATH,
        method: "DELETE",
        respond: async () => {
          await gate;
          return jsonResponse(200, journeyDeletionEnvelope(JOURNEY_RECEIPT));
        },
      },
    ]);

    // Act: send, observe the pending notice, then complete it.
    await openJourneyConfirmation();
    typeJourney("Career transition");
    fireEvent.click(screen.getByRole<HTMLButtonElement>("button", { name: DELETE_JOURNEY_LABEL }));

    // Assert: the pending state is a polite status and every control is disabled meanwhile.
    const pending = await screen.findByRole("status");
    expect(pending.textContent).toContain("journey deletion is running");
    expect(
      screen.getByRole<HTMLButtonElement>("button", { name: DELETE_JOURNEY_LABEL }).disabled,
    ).toBe(true);

    // Assert: the complete state announces itself and renders the receipt as evidence.
    release?.();
    await waitFor(() => {
      expect(regionText()).toContain("The journey was deleted");
    });
    const complete = within(region()).getByRole("status", { name: "" });
    expect(complete).toBeDefined();
    const table = within(region()).getByRole("table");
    expect(table.textContent).toContain("journeys");
    expect(table.textContent).toContain("goals");
    // A zero count stays visible rather than being hidden.
    expect(table.textContent).toContain("skill_profiles");
    expect(table.textContent).toContain("0");
    expect(regionText()).toContain(JOURNEY_RECEIPT.receipt_hash);
  });

  it("announces a refusal that is not stale and keeps the journey", async () => {
    // Arrange
    renderRegion([
      {
        path: DELETE_JOURNEY_PATH,
        method: "DELETE",
        respond: () =>
          jsonResponse(404, failureBody("NOT_FOUND", "No journey with that identifier is visible.")),
      },
    ]);

    // Act
    await openJourneyConfirmation();
    typeJourney("Career transition");
    fireEvent.click(screen.getByRole<HTMLButtonElement>("button", { name: DELETE_JOURNEY_LABEL }));

    // Assert: an alert names the closed code and the journey is not reported as deleted.
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("NOT_FOUND");
    expect(regionText()).toContain("Nothing was deleted, and the journey remains");
    expect(regionText()).not.toContain("The journey was deleted");
  });
});
