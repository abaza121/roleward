import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { JourneySummary } from "../../api/client";
import type { DeletionReceipt } from "../../api/account";
import { AppProviders } from "../../app/providers";
import {
  failureBody,
  jsonResponse,
  journeySummary,
  SESSION_VIEW,
  sessionResponse,
  stubFetch,
  successBody,
} from "../../test/apiStubs";
import type { ApiStub, StubbedRequest } from "../../test/apiStubs";
import { SessionProvider } from "../auth/SessionProvider";
import { AccountData } from "./AccountData";

/**
 * Component tests for the account data controls.
 *
 * Every value is synthetic: the address uses the reserved `.test` domain, the CSRF token is an
 * obvious placeholder, the journey and run identifiers are invented and the receipt describes an
 * invented account with invented counts. The stubs answer the session, journey, deletion and logout
 * routes in the envelopes the contract publishes, so an assertion is about the page's behaviour
 * rather than about a hand-built document that drifted from the contract.
 *
 * The tests are the section's acceptance: what is removed and what is retained before anything is
 * sent, the derived account generation, one CSRF-protected request, the exact typed confirmation,
 * both generations on a stale refusal with an explicit reload and no automatic retry, announced
 * pending, refused and complete states, the receipt as returned, the sign-out after success and the
 * absence of a dark-pattern default.
 */

/** Session route the shell reads before the section may offer anything. */
const SESSION_PATH = "/api/v1/auth/session";

/** The account's own journey list, read to derive the generation. */
const JOURNEYS_PATH = "/api/v1/journeys";

/** The one deletion route. */
const ACCOUNT_PATH = "/api/v1/account";

/** Sign-out route the success path calls once. */
const LOGOUT_PATH = "/api/v1/auth/logout";

/** Second journey the generation test lists beside the first. */
const SECOND_JOURNEY_ID = "journey:01a24276-7600-71e9-a083-f932b7e2d624";

/** Operation run identifier the synthetic account envelope names; never generated on this side. */
const RUN_ID = "run:01a24276-7600-71e9-a083-f932b7e2d625";

/** Label of the control that opens the separate confirmation step. */
const OPEN_LABEL = "Open the deletion confirmation";

/** Label of the typed confirmation field. */
const CONFIRM_LABEL = "Type the email address of this account to confirm";

/** Label of the one destructive action. */
const DELETE_LABEL = "Delete this account and all of its data";

/** Label of the explicit generation reload in the stale and refused notices. */
const RELOAD_LABEL = "Read the account generation again";

/** The receipt a successful synthetic account deletion returns, with a zero row kept visible. */
const RECEIPT: DeletionReceipt = {
  schema_version: 1,
  target: "account",
  journey_id: null,
  counts: [
    { schema_version: 1, table: "journeys", rows: 1 },
    { schema_version: 1, table: "records", rows: 24 },
    { schema_version: 1, table: "sessions", rows: 2 },
    { schema_version: 1, table: "deletion_receipts", rows: 0 },
  ],
  deleted_at: "2026-12-11T10:15:00Z",
  receipt_hash: "2f7c4d1e8b7a6053c4d2e10f9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d3e2f1a0b",
};

/** The requests the section sent in one test, newest last. */
let requests: StubbedRequest[] = [];

/**
 * Builds the success envelope the account deletion route publishes.
 *
 * The envelope carries the operation identifier and the run the transaction belongs to as well as
 * the receipt, because a page that renders evidence should be tested against the document the
 * server really answers with, not a shortened one.
 * @param receipt Receipt the transaction wrote.
 * @returns The enveloped account deletion document.
 */
function deletionEnvelope(receipt: DeletionReceipt): unknown {
  return {
    schema_version: 1,
    status: "complete",
    operation: "delete_account",
    run_id: RUN_ID,
    result: receipt,
  };
}

/**
 * Builds the success response of the journey list route.
 * @param journeys Summaries the account's list returns.
 * @returns The enveloped journey list response.
 */
function journeysResponse(journeys: readonly JourneySummary[]): Response {
  return jsonResponse(200, successBody({ schema_version: 1, journeys }));
}

/** The success response of the logout route, which the provider reads for `logged_out`. */
function logoutSuccess(): Response {
  return jsonResponse(200, successBody({ schema_version: 1, logged_out: true }));
}

/**
 * Installs the fetch stub and clears the shared request log.
 *
 * The session and logout answers are defaults appended after the test's own table, so a test that
 * wants the logout refused supplies its own answer for that path and keeps every other request
 * described explicitly.
 * @param stubs Answers the test describes, matched before the defaults.
 */
function install(stubs: readonly ApiStub[]): void {
  requests = [];
  const answers: readonly ApiStub[] = [
    ...stubs,
    { path: SESSION_PATH, respond: () => sessionResponse() },
    { path: LOGOUT_PATH, method: "POST", respond: () => logoutSuccess() },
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
 * Mounts the section inside the shell's providers with one stubbed fetch table.
 * @param stubs Answers the test describes; the session and a successful logout are defaults.
 */
function renderSection(stubs: readonly ApiStub[]): void {
  install(stubs);
  render(
    <AppProviders>
      <SessionProvider>
        <AccountData />
      </SessionProvider>
    </AppProviders>,
  );
}

/** The section's own region. */
function section(): HTMLElement {
  return screen.getByRole("region", { name: "Delete your account" });
}

/** The section's whole rendered text. */
function sectionText(): string {
  return section().textContent ?? "";
}

/** Every deletion request the section sent, in order. */
function deletionRequests(): StubbedRequest[] {
  return requests.filter((request) => request.method === "DELETE" && request.url === ACCOUNT_PATH);
}

/** Every journey-list request the section sent, in order. */
function journeyReads(): StubbedRequest[] {
  return requests.filter((request) => request.method === "GET" && request.url === JOURNEYS_PATH);
}

/** Every logout request the section sent, in order. */
function logoutRequests(): StubbedRequest[] {
  return requests.filter((request) => request.method === "POST" && request.url === LOGOUT_PATH);
}

/**
 * Waits for the section to show the signed-in state, then opens the confirmation step.
 *
 * The session read settles before any control exists, and the generation read settles after the
 * step is open; a test that asserts on either waits for the text rather than for a timer.
 * @returns Nothing; the step is open when this resolves.
 */
async function openConfirmation(): Promise<void> {
  fireEvent.click(
    await screen.findByRole<HTMLButtonElement>("button", { name: OPEN_LABEL }),
  );
  await screen.findByLabelText(CONFIRM_LABEL);
}

/**
 * Types one value into the confirmation field.
 * @param value Exact or near-match text the learner would type.
 */
function typeConfirmation(value: string): void {
  fireEvent.change(screen.getByLabelText<HTMLInputElement>(CONFIRM_LABEL), {
    target: { value },
  });
}

/**
 * Waits for one generation number to be the number the page displays.
 * @param version Account generation the read reported.
 */
async function expectGeneration(version: number): Promise<void> {
  await waitFor(() => {
    expect(sectionText()).toContain(`Account generation: ${String(version)}`);
  });
}

/**
 * Waits for the completed state and its receipt region.
 * @returns The receipt table once the completion notice is rendered.
 */
async function expectComplete(): Promise<HTMLElement> {
  await waitFor(() => {
    expect(sectionText()).toContain("The account was deleted");
  });
  return within(section()).getByRole("table");
}

/**
 * Clicks the one destructive action after typing the exact address.
 * @param version Account generation the confirmation resolved to.
 */
async function sendDeletion(version: number): Promise<void> {
  await expectGeneration(version);
  typeConfirmation(SESSION_VIEW.email);
  fireEvent.click(screen.getByRole<HTMLButtonElement>("button", { name: DELETE_LABEL }));
}

beforeEach(() => {
  requests = [];
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("AccountData", () => {
  it("describes what is removed and what is retained before anything is sent", async () => {
    // Arrange
    renderSection([]);
    await screen.findByRole("button", { name: OPEN_LABEL });

    // Act
    const text = sectionText();
    const headings = within(section()).getAllByRole("heading");

    // Assert: the policy, not a live count, and no request but the session read.
    expect(headings).toHaveLength(1);
    expect(within(section()).getByRole("heading", { level: 2 })).toBeDefined();
    expect(text).toContain("every journey this account holds");
    expect(text).toContain("plans, source packs, passages, notebooks, lessons");
    expect(text).toContain("turns, attempts, evaluations, evidence, projections, readiness reports");
    expect(text).toContain("the account record and its sessions");
    expect(text).toContain("A hashed deletion receipt is retained");
    expect(text).toContain("it carries none of your content");
    expect(text).toContain("Nothing here counts your stored data");
    expect(deletionRequests()).toHaveLength(0);
    expect(journeyReads()).toHaveLength(0);
  });

  it("derives the account generation from the highest journey version and sends one CSRF-protected request", async () => {
    // Arrange
    renderSection([
      {
        path: JOURNEYS_PATH,
        respond: () =>
          journeysResponse([
            journeySummary({ version: 2 }),
            journeySummary({ journey_id: SECOND_JOURNEY_ID, title: "Second journey", version: 7 }),
          ]),
      },
      { path: ACCOUNT_PATH, method: "DELETE", respond: () => jsonResponse(200, deletionEnvelope(RECEIPT)) },
    ]);

    // Act
    await openConfirmation();
    await sendDeletion(7);
    await expectComplete();

    // Assert: one request, the in-memory token, the derived generation and no replay key.
    const sent = deletionRequests();
    expect(sent).toHaveLength(1);
    expect(sent[0]?.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(sent[0]?.headers.has("Idempotency-Key")).toBe(false);
    expect(sent[0]?.body).toMatchObject({
      confirmed: true,
      expected_version: 7,
      schema_version: 1,
    });
    expect(journeyReads()).toHaveLength(1);
  });

  it("derives generation one only when the account holds no journey", async () => {
    // Arrange
    renderSection([
      { path: JOURNEYS_PATH, respond: () => journeysResponse([]) },
      { path: ACCOUNT_PATH, method: "DELETE", respond: () => jsonResponse(200, deletionEnvelope(RECEIPT)) },
    ]);

    // Act
    await openConfirmation();
    await sendDeletion(1);
    await expectComplete();

    // Assert
    expect(deletionRequests()[0]?.body).toMatchObject({ expected_version: 1 });
  });

  it("keeps the destructive action disabled until the signed-in address is typed exactly", async () => {
    // Arrange
    renderSection([
      { path: JOURNEYS_PATH, respond: () => journeysResponse([journeySummary({ version: 2 })]) },
    ]);
    await openConfirmation();
    await expectGeneration(2);
    const deleteButton = screen.getByRole<HTMLButtonElement>("button", { name: DELETE_LABEL });
    const typed = screen.getByLabelText<HTMLInputElement>(CONFIRM_LABEL);

    // Act: a different case, surrounding whitespace and a different address are all near matches.
    const nearMatches = [
      SESSION_VIEW.email.toUpperCase(),
      ` ${SESSION_VIEW.email}`,
      `${SESSION_VIEW.email} `,
      "learner@example.tests",
    ];
    for (const value of nearMatches) {
      fireEvent.change(typed, { target: { value } });
      expect(deleteButton.disabled).toBe(true);
      expect(sectionText()).toContain("That is not the exact address");
      fireEvent.click(deleteButton);
    }

    // Assert: nothing was sent, the expected address is visible, and only the exact value enables it.
    expect(deletionRequests()).toHaveLength(0);
    expect(sectionText()).toContain(`The exact address is ${SESSION_VIEW.email}`);
    expect(within(section()).queryAllByRole("checkbox")).toHaveLength(0);
    fireEvent.change(typed, { target: { value: SESSION_VIEW.email } });
    expect(deleteButton.disabled).toBe(false);
    expect(sectionText()).toContain("The address matches");
  });

  it("shows both generations on a stale refusal, keeps the typed confirmation and reloads only when asked", async () => {
    // Arrange: the first request is refused as stale, the second after the reload commits.
    let journeyVersion = 2;
    let deletionAttempts = 0;
    renderSection([
      {
        path: JOURNEYS_PATH,
        respond: () => journeysResponse([journeySummary({ version: journeyVersion })]),
      },
      {
        path: ACCOUNT_PATH,
        method: "DELETE",
        respond: () => {
          deletionAttempts += 1;
          if (deletionAttempts === 1) {
            return jsonResponse(
              409,
              failureBody("STALE_VERSION", "The account generation moved on.", {
                details: { expected_version: 2, actual_version: 3 },
              }),
            );
          }
          return jsonResponse(200, deletionEnvelope(RECEIPT));
        },
      },
    ]);

    // Act: one confirmed request is answered as stale.
    await openConfirmation();
    await sendDeletion(2);
    const alert = await screen.findByRole("alert");

    // Assert: both versions, the typed value and a disabled action, with exactly one request sent.
    const alertText = alert.textContent ?? "";
    expect(alertText).toContain("asked to delete the account at generation 2");
    expect(alertText).toContain("The server holds generation 3");
    expect(alertText).toContain("Reported error code: STALE_VERSION");
    expect(alertText).toContain("Nothing was deleted");
    expect(screen.getByLabelText<HTMLInputElement>(CONFIRM_LABEL).value).toBe(SESSION_VIEW.email);
    expect(screen.getByRole<HTMLButtonElement>("button", { name: DELETE_LABEL }).disabled).toBe(true);
    expect(deletionRequests()).toHaveLength(1);

    // Act: the reload is explicit, and the typed value survives it.
    journeyVersion = 3;
    fireEvent.click(within(alert).getByRole<HTMLButtonElement>("button", { name: RELOAD_LABEL }));
    await expectGeneration(3);

    // Assert: reloading sent no deletion, cleared the stale notice and left the confirmation intact.
    expect(deletionRequests()).toHaveLength(1);
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByLabelText<HTMLInputElement>(CONFIRM_LABEL).value).toBe(SESSION_VIEW.email);
    expect(screen.getByRole<HTMLButtonElement>("button", { name: DELETE_LABEL }).disabled).toBe(false);

    // Act: the explicit second activation sends the reloaded generation.
    fireEvent.click(screen.getByRole<HTMLButtonElement>("button", { name: DELETE_LABEL }));
    await expectComplete();

    // Assert
    expect(deletionRequests()).toHaveLength(2);
    expect(deletionRequests()[1]?.body).toMatchObject({ expected_version: 3 });
  });

  it("names the published code on any other refusal and keeps the account", async () => {
    // Arrange
    renderSection([
      { path: JOURNEYS_PATH, respond: () => journeysResponse([journeySummary({ version: 2 })]) },
      {
        path: ACCOUNT_PATH,
        method: "DELETE",
        respond: () =>
          jsonResponse(
            403,
            failureBody("ACCESS_DENIED", "The request token did not match the session.", {
              retryable: false,
            }),
          ),
      },
    ]);

    // Act
    await openConfirmation();
    await sendDeletion(2);
    const alert = await screen.findByRole("alert");

    // Assert: the code is printed, the account remains, the typed value is kept and no receipt exists.
    const alertText = alert.textContent ?? "";
    expect(alertText).toContain("Reported error code: ACCESS_DENIED");
    expect(alertText).toContain("The request token did not match the session.");
    expect(alertText).toContain("Nothing was deleted, and the account remains");
    expect(alertText).toContain("will not succeed on retry");
    expect(sectionText()).not.toContain("The account was deleted");
    expect(screen.getByLabelText<HTMLInputElement>(CONFIRM_LABEL).value).toBe(SESSION_VIEW.email);
    expect(logoutRequests()).toHaveLength(0);
    expect(screen.getByRole<HTMLButtonElement>("button", { name: DELETE_LABEL }).disabled).toBe(true);

    // Act: the explicit reload is the only retry path, and it does not resend the deletion.
    const dismissed = screen.queryByRole("alert");
    expect(dismissed).not.toBeNull();
    fireEvent.click(within(dismissed ?? section()).getByRole<HTMLButtonElement>("button", { name: RELOAD_LABEL }));
    await expectGeneration(2);
    expect(deletionRequests()).toHaveLength(1);
  });

  it("announces the running deletion and disables every control while one request is pending", async () => {
    // Arrange: the deletion never settles, so the pending state is the one the test observes.
    renderSection([
      { path: JOURNEYS_PATH, respond: () => journeysResponse([journeySummary({ version: 2 })]) },
      {
        path: ACCOUNT_PATH,
        method: "DELETE",
        respond: () => new Promise<Response>(() => {
          // A response that never arrives keeps every control disabled for the assertion below.
        }),
      },
    ]);

    // Act
    await openConfirmation();
    await sendDeletion(2);

    // Assert: one live status, the input and both actions disabled, and no sign-out yet.
    await waitFor(() => {
      expect(sectionText()).toContain("The deletion is running");
    });
    const status = within(section()).getByRole("status");
    expect(status.getAttribute("aria-live")).toBe("polite");
    expect(sectionText()).toContain("Every control in this confirmation step is disabled");
    expect(screen.getByLabelText<HTMLInputElement>(CONFIRM_LABEL).disabled).toBe(true);
    const buttons = within(section()).getAllByRole<HTMLButtonElement>("button");
    expect(buttons.length).toBeGreaterThan(0);
    for (const control of buttons) {
      expect(control.disabled).toBe(true);
    }
    expect(logoutRequests()).toHaveLength(0);
  });

  it("shows the receipt as returned, announces completion and signs the browser out once", async () => {
    // Arrange: the logout is refused because the deletion already removed the sessions.
    renderSection([
      { path: JOURNEYS_PATH, respond: () => journeysResponse([journeySummary({ version: 2 })]) },
      { path: ACCOUNT_PATH, method: "DELETE", respond: () => jsonResponse(200, deletionEnvelope(RECEIPT)) },
      {
        path: LOGOUT_PATH,
        method: "POST",
        respond: () =>
          jsonResponse(401, failureBody("UNAUTHENTICATED", "No session was presented.")),
      },
    ]);

    // Act
    await openConfirmation();
    await sendDeletion(2);
    const table = await expectComplete();

    // Assert: every count of the receipt, including the zero, plus the two durable facts.
    expect(within(table).getByText("Rows the server removed, by stored family")).toBeDefined();
    for (const [family, rows] of [
      ["journeys", "1"],
      ["records", "24"],
      ["sessions", "2"],
      ["deletion_receipts", "0"],
    ] as const) {
      expect(within(table).getByText(family)).toBeDefined();
      expect(within(table).getByText(rows)).toBeDefined();
    }
    expect(sectionText()).toContain(RECEIPT.deleted_at);
    expect(sectionText()).toContain(RECEIPT.receipt_hash);
    expect(sectionText()).toContain("The receipt below is the server’s evidence");
    const status = within(section()).getByRole("status");
    expect(status.getAttribute("aria-live")).toBe("polite");
    expect(within(section()).queryByRole("button", { name: DELETE_LABEL })).toBeNull();

    // Assert: the sign-out is the one request after the receipt, carries the token, and the completed
    // state stays rendered even though the server refused the logout.
    expect(logoutRequests()).toHaveLength(1);
    expect(logoutRequests()[0]?.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(sectionText()).not.toContain("Waiting for a signed-in session");
  });

  it("returns to the unchanged page when the confirmation is cancelled", async () => {
    // Arrange
    renderSection([
      { path: JOURNEYS_PATH, respond: () => journeysResponse([journeySummary({ version: 2 })]) },
    ]);
    await openConfirmation();
    await expectGeneration(2);
    typeConfirmation("learner@example.test");

    // Act
    fireEvent.click(screen.getByRole<HTMLButtonElement>("button", { name: "Cancel" }));
    const reopen = await screen.findByRole<HTMLButtonElement>("button", { name: OPEN_LABEL });

    // Assert: no deletion was sent, the description returned, and reopening starts with an empty field.
    expect(deletionRequests()).toHaveLength(0);
    expect(sectionText()).toContain("Opening the confirmation sends nothing");
    expect(within(section()).queryByLabelText(CONFIRM_LABEL)).toBeNull();
    fireEvent.click(reopen);
    await screen.findByLabelText(CONFIRM_LABEL);
    expect(screen.getByLabelText<HTMLInputElement>(CONFIRM_LABEL).value).toBe("");
    expect(journeyReads()).toHaveLength(2);
  });

  it("keeps the deletion unavailable when the account generation cannot be read, until a reload succeeds", async () => {
    // Arrange: the first generation read fails, the explicit reload succeeds.
    let reads = 0;
    renderSection([
      {
        path: JOURNEYS_PATH,
        respond: () => {
          reads += 1;
          return reads === 1
            ? jsonResponse(503, failureBody("SOURCE_UNAVAILABLE", "The journey list is unavailable.", {
                retryable: true,
              }))
            : journeysResponse([journeySummary({ version: 4 })]);
        },
      },
    ]);

    // Act
    await openConfirmation();
    const alert = await screen.findByRole("alert");

    // Assert: the action is disabled, an exact address cannot enable it, and no request was sent.
    expect(alert.textContent ?? "").toContain("The account generation could not be read");
    typeConfirmation(SESSION_VIEW.email);
    expect(screen.getByRole<HTMLButtonElement>("button", { name: DELETE_LABEL }).disabled).toBe(true);
    fireEvent.click(screen.getByRole<HTMLButtonElement>("button", { name: DELETE_LABEL }));
    expect(deletionRequests()).toHaveLength(0);

    // Act
    fireEvent.click(within(alert).getByRole<HTMLButtonElement>("button", { name: RELOAD_LABEL }));
    await expectGeneration(4);

    // Assert
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByRole<HTMLButtonElement>("button", { name: DELETE_LABEL }).disabled).toBe(false);
  });

  it("never focuses the destructive action and keeps every control native and labelled", async () => {
    // Arrange
    renderSection([
      { path: JOURNEYS_PATH, respond: () => journeysResponse([journeySummary({ version: 2 })]) },
    ]);
    await openConfirmation();
    await expectGeneration(2);

    // Act
    const destructive = screen.getByRole<HTMLButtonElement>("button", { name: DELETE_LABEL });
    const group = screen.getByRole("group");

    // Assert: the step itself holds focus, the action is disabled, and both actions are buttons.
    expect(document.activeElement === destructive).toBe(false);
    expect(document.activeElement === group).toBe(true);
    expect(destructive.disabled).toBe(true);
    expect(destructive instanceof HTMLButtonElement).toBe(true);
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Cancel" }) instanceof HTMLButtonElement).toBe(true);
    expect(screen.getByLabelText(CONFIRM_LABEL) instanceof HTMLInputElement).toBe(true);
  });
});
