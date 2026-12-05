import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../../api/client";
import {
  CorrectionAttempts,
  readCorrectionVersion,
  submitCorrection,
} from "../../api/i1Analysis";
import type {
  CorrectionDecision,
  CorrectionIntent,
  GapReviewTarget,
} from "../../api/i1Analysis";
import { failureBody, jsonResponse, successBody } from "../../test/apiStubs";
import { CorrectionForm } from "./CorrectionForm";

/**
 * Tests for the I1.32 analysis client and correction form.
 *
 * Every fixture is synthetic: invented journey, profile, gap and claim identifiers, an invented
 * requirement sentence and an invented note, so no real CV or job text appears here. Nothing leaves
 * the process: the transport is a stubbed `fetch` table in this file, which is the workspace's
 * existing stub pattern, and no request reaches a host.
 *
 * What the tests prove is what the card claims. The client sends the displayed expected version,
 * the session's CSRF token and one replay key per attempt, keeps that key when the same decision is
 * retried, mints a new one when the decision changes, and turns the two documented 409s into typed
 * outcomes instead of exceptions. The form has labelled confirm, correct and remove controls, ties
 * each validation message to its control, asks for confirmation before removing, keeps every value
 * the learner entered when a request is refused, refreshes the displayed version only when the
 * learner asks, disables its controls while a request is in flight, and never renders entered text
 * as markup.
 *
 * jsdom cannot press Enter on a native button and this workspace has no `user-event` dependency, so
 * the keyboard evidence here is the controls' own semantics: real `button`, `input`, `select` and
 * `textarea` elements with a label bound to each, `aria-describedby` on the message, and focus moved
 * by the form to the control that needs it. A live-browser keyboard and axe pass belongs to I1.36,
 * which mounts the review page on a route.
 */

/** Synthetic journey identifier every request is scoped to. */
const JOURNEY_ID = "journey:0190f3a0-0000-7000-8000-abcdefabcdef";

/** Synthetic analysis identifier under review. */
const GAP_ID = "gap:0190f3a0-1000-7000-8000-abcdefabcdef";

/** Synthetic profile identifier the correction is recorded on. */
const PROFILE_ID = "profile:0190f3a0-2000-7000-8000-abcdefabcdef";

/** Synthetic self-reported claim the learner can cite. */
const CLAIM_ID = "claim:0190f3a0-4000-7000-8000-abcdefabcdef";

/** Synthetic session token; an obvious placeholder, never a real credential. */
const CSRF_TOKEN = "csrf-synthetic-token";

/** The review version the form displays, asserting analysis version 3 and profile version 2. */
const TARGET: GapReviewTarget = {
  journeyId: JOURNEY_ID,
  gapId: GAP_ID,
  expectedVersion: 3,
  profileId: PROFILE_ID,
  expectedProfileVersion: 2,
};

/** One request the stubbed transport received, as the test needs to inspect it. */
type RecordedRequest = {
  /** Path the client requested, including the `/api/v1` prefix. */
  readonly url: string;
  /** Upper-case HTTP method. */
  readonly method: string;
  /** Parsed JSON body, or `undefined` when the request carried none. */
  readonly body: unknown;
  /** Headers the client sent. */
  readonly headers: Headers;
};

/** What one stubbed answer is given: the request the client made. */
type Answer = (request: RecordedRequest) => Response | Promise<Response>;

/**
 * Installs a fetch stub that answers each call in order and records every request.
 *
 * An answer script is deliberately sequential rather than path-matched: each test asserts the exact
 * number and order of requests its flow makes, so a call the test did not describe fails loudly
 * instead of silently receiving a response meant for another route.
 * @param answers Responses in the order the client is expected to ask for them.
 * @returns The recorded requests, filled as the flow runs.
 */
function stubTransport(answers: readonly Answer[]): RecordedRequest[] {
  const recorded: RecordedRequest[] = [];
  let next = 0;
  vi.stubGlobal(
    "fetch",
    (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const rawBody = init?.body;
      const body: unknown = typeof rawBody === "string" ? JSON.parse(rawBody) : undefined;
      const request: RecordedRequest = {
        url: String(input),
        method: (init?.method ?? "GET").toUpperCase(),
        body,
        headers: new Headers(init?.headers),
      };
      recorded.push(request);
      const answer = answers[next];
      next += 1;
      if (answer === undefined) {
        return Promise.reject(new Error(`unexpected request ${request.method} ${request.url}`));
      }
      return Promise.resolve(answer(request));
    },
  );
  return recorded;
}

/**
 * Reads one member of a recorded JSON body without trusting its shape.
 * @param request Recorded request whose body is inspected.
 * @param key Member to read.
 * @returns The member, or `undefined` when the body is absent or not an object.
 */
function bodyMember(request: RecordedRequest | undefined, key: string): unknown {
  if (request === undefined || typeof request.body !== "object" || request.body === null) {
    return undefined;
  }
  return (request.body as Record<string, unknown>)[key];
}

/**
 * Reads the current value of a form control without asserting its concrete type.
 * @param element Control the test looked up by its label.
 * @returns The control's value, or the empty string for an element without one.
 */
function valueOf(element: HTMLElement): string {
  if (
    element instanceof HTMLInputElement ||
    element instanceof HTMLTextAreaElement ||
    element instanceof HTMLSelectElement
  ) {
    return element.value;
  }
  return "";
}

/**
 * Reports whether a checkbox or radio is checked.
 * @param element Control the test looked up by its role.
 * @returns True when the control is checked.
 */
function isChecked(element: HTMLElement): boolean {
  return element instanceof HTMLInputElement && element.checked;
}

/**
 * Reports whether a form control is disabled.
 * @param element Control the test looked up by its role or label.
 * @returns True when the control is disabled.
 */
function isDisabled(element: HTMLElement): boolean {
  if (
    element instanceof HTMLInputElement ||
    element instanceof HTMLTextAreaElement ||
    element instanceof HTMLSelectElement ||
    element instanceof HTMLButtonElement ||
    element instanceof HTMLFieldSetElement
  ) {
    return element.disabled;
  }
  return false;
}

/**
 * Builds the committed review document the form reads: only the members it renders.
 *
 * The client narrows a success payload to the generated result type without re-validating it,
 * because the payload comes from this project's own server; a fixture that restated the whole
 * `GapReviewResult` would duplicate that contract in the test rather than prove the form.
 * @param intent The decision that committed.
 * @param options Replay flag and the versions the commit assigned.
 * @returns The success envelope body.
 */
function committedBody(
  intent: CorrectionIntent,
  options: { replayed?: boolean; analysisVersion?: number; profileVersion?: number } = {},
): unknown {
  return successBody({
    schema_version: 1,
    intent,
    replayed: options.replayed ?? false,
    analysis_version: options.analysisVersion ?? 4,
    profile_version: options.profileVersion ?? 3,
  });
}

/**
 * Wraps the shared synthetic failure envelope for one conflict.
 * @param code Conflict code the route documents.
 * @param message Safe message the route publishes.
 * @param details Allowlisted version details, when the failure carries them.
 * @returns A 409 response with the failure envelope.
 */
function conflictResponse(
  code: "STALE_VERSION" | "IDEMPOTENCY_CONFLICT",
  message: string,
  details: Record<string, number> = {},
): Response {
  return jsonResponse(409, failureBody(code, message, { retryable: true, details }));
}

/** A confirm decision with the learner's own reason. */
const CONFIRM: CorrectionDecision = { intent: "confirm", note: "This matches my experience." };

/** A correction stating a claim, resting on the synthetic self-reported claim. */
const CORRECTION: CorrectionDecision = {
  intent: "correct",
  classification: "partially_supported",
  citations: [{ claimId: CLAIM_ID, version: 2 }],
  note: "I used this in a smaller scope than the advert describes.",
};

/** The claim offered for citation by the form tests. */
const CITATIONS = [{ claimId: CLAIM_ID, version: 2 }];

/** The mapping the form renders, with an invented requirement sentence. */
const SUBJECT = {
  requirementText: "Design reliable HTTP APIs for internal services.",
  skillId: "skill:http-api-design",
};

/**
 * Renders the correction form against the shared synthetic target.
 * @param options Members a test replaces, for example a hostile requirement sentence.
 * @returns The rendered container.
 */
function renderForm(
  options: {
    subject?: { requirementText: string | null; skillId: string };
    citations?: readonly { claimId: string; version: number }[];
    onCommitted?: (result: unknown) => void;
  } = {},
): HTMLElement {
  const { container } = render(
    <CorrectionForm
      citations={options.citations ?? CITATIONS}
      csrfToken={CSRF_TOKEN}
      onCommitted={options.onCommitted}
      subject={options.subject ?? SUBJECT}
      target={TARGET}
    />,
  );
  return container;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("submitCorrection", () => {
  it("sends the displayed version, the session token and the attempt's replay key", async () => {
    const recorded = stubTransport([
      () => jsonResponse(200, committedBody("confirm", { analysisVersion: 4 })),
    ]);
    const attempts = new CorrectionAttempts({
      mint: () => "synthetic-key-1",
      clock: () => new Date("2026-12-05T09:30:00Z"),
    });
    const attempt = attempts.begin(TARGET, CONFIRM);

    const outcome = await submitCorrection({
      target: TARGET,
      decision: CONFIRM,
      attempt,
      csrfToken: CSRF_TOKEN,
    });

    expect(recorded).toHaveLength(1);
    const [request] = recorded;
    expect(request?.method).toBe("PUT");
    expect(request?.url).toBe(`/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/gap-review`);
    expect(request?.headers.get("X-CSRF-Token")).toBe(CSRF_TOKEN);
    expect(request?.headers.get("Idempotency-Key")).toBe("synthetic-key-1");
    expect(bodyMember(request, "expected_version")).toBe(3);
    expect(bodyMember(request, "gap_id")).toBe(GAP_ID);
    expect(bodyMember(request, "profile_id")).toBe(PROFILE_ID);
    expect(bodyMember(request, "expected_profile_version")).toBe(2);
    expect(bodyMember(request, "intent")).toBe("confirm");
    expect(bodyMember(request, "note")).toBe(CONFIRM.note);
    expect(bodyMember(request, "corrected_at")).toBe("2026-12-05T09:30:00.000Z");
    expect(bodyMember(request, "classification")).toBeNull();
    expect(bodyMember(request, "claim_refs")).toEqual([]);
    expect(outcome.kind).toBe("committed");
    expect(outcome.kind === "committed" ? outcome.result.analysis_version : null).toBe(4);
  });

  it("sends a correction's statement with each cited claim pinned to its version", async () => {
    const recorded = stubTransport([() => jsonResponse(200, committedBody("correct"))]);
    const attempts = new CorrectionAttempts({ mint: () => "synthetic-key-2" });

    await submitCorrection({
      target: TARGET,
      decision: CORRECTION,
      attempt: attempts.begin(TARGET, CORRECTION),
      csrfToken: CSRF_TOKEN,
    });

    const [request] = recorded;
    expect(bodyMember(request, "intent")).toBe("correct");
    expect(bodyMember(request, "classification")).toBe("partially_supported");
    expect(bodyMember(request, "claim_refs")).toEqual([
      { schema_version: 1, id: CLAIM_ID, version: 2 },
    ]);
  });

  it("replays the same key and instant when the same decision is retried", async () => {
    const recorded = stubTransport([
      () => jsonResponse(200, committedBody("confirm", { analysisVersion: 4 })),
      () => jsonResponse(200, committedBody("confirm", { analysisVersion: 4, replayed: true })),
    ]);
    const attempts = new CorrectionAttempts({
      mint: () => "synthetic-key-replay",
      clock: () => new Date("2026-12-05T09:30:00Z"),
    });

    const first = await submitCorrection({
      target: TARGET,
      decision: CONFIRM,
      attempt: attempts.begin(TARGET, CONFIRM),
      csrfToken: CSRF_TOKEN,
    });
    const retry = await submitCorrection({
      target: TARGET,
      decision: CONFIRM,
      attempt: attempts.begin(TARGET, CONFIRM),
      csrfToken: CSRF_TOKEN,
    });

    expect(recorded.map((request) => request.headers.get("Idempotency-Key"))).toEqual([
      "synthetic-key-replay",
      "synthetic-key-replay",
    ]);
    expect(bodyMember(recorded[0], "corrected_at")).toBe(bodyMember(recorded[1], "corrected_at"));
    expect(first.kind).toBe("committed");
    expect(retry.kind === "committed" ? retry.result.replayed : null).toBe(true);
    expect(attempts.current?.idempotencyKey).toBe("synthetic-key-replay");
  });

  it("mints a new key when the decision changes and none while it does not", () => {
    let minted = 0;
    const attempts = new CorrectionAttempts({
      mint: () => {
        minted += 1;
        return `synthetic-key-${String(minted)}`;
      },
      clock: () => new Date("2026-12-05T09:30:00Z"),
    });

    const first = attempts.begin(TARGET, CONFIRM);
    const again = attempts.begin(TARGET, CONFIRM);
    const restated = attempts.begin({ ...TARGET, expectedVersion: 4 }, CONFIRM);
    const changed = attempts.begin(TARGET, { intent: "confirm", note: "A different reason." });

    expect(again).toEqual(first);
    expect(restated.idempotencyKey).not.toBe(first.idempotencyKey);
    expect(changed.idempotencyKey).not.toBe(first.idempotencyKey);
    expect(minted).toBe(3);
  });

  it("forgets the attempt when the caller clears it, so the next send is a new attempt", () => {
    let minted = 0;
    const attempts = new CorrectionAttempts({
      mint: () => {
        minted += 1;
        return `synthetic-key-${String(minted)}`;
      },
    });
    const first = attempts.begin(TARGET, CONFIRM);
    attempts.clear();

    expect(attempts.current).toBeNull();
    expect(attempts.begin(TARGET, CONFIRM).idempotencyKey).not.toBe(first.idempotencyKey);
  });

  it("turns a stale version into a typed outcome carrying both versions", async () => {
    stubTransport([
      () =>
        conflictResponse("STALE_VERSION", "The analysis changed since the version you reviewed.", {
          expected_version: 3,
          actual_version: 4,
        }),
    ]);

    const outcome = await submitCorrection({
      target: TARGET,
      decision: CONFIRM,
      attempt: new CorrectionAttempts({ mint: () => "synthetic-key-stale" }).begin(
        TARGET,
        CONFIRM,
      ),
      csrfToken: CSRF_TOKEN,
    });

    expect(outcome).toEqual({
      kind: "stale",
      expectedVersion: 3,
      actualVersion: 4,
      message: "The analysis changed since the version you reviewed.",
    });
  });

  it("keeps a conflict typed when the failure carries no version details", async () => {
    stubTransport([() => conflictResponse("STALE_VERSION", "The saved review moved on.")]);

    const outcome = await submitCorrection({
      target: TARGET,
      decision: CONFIRM,
      attempt: new CorrectionAttempts({ mint: () => "synthetic-key-nodetail" }).begin(
        TARGET,
        CONFIRM,
      ),
      csrfToken: CSRF_TOKEN,
    });

    expect(outcome).toEqual({
      kind: "stale",
      expectedVersion: 3,
      actualVersion: null,
      message: "The saved review moved on.",
    });
  });

  it("reports an idempotency conflict distinctly from a stale version", async () => {
    stubTransport([
      () =>
        conflictResponse(
          "IDEMPOTENCY_CONFLICT",
          "This request key already committed a different request.",
        ),
    ]);

    const outcome = await submitCorrection({
      target: TARGET,
      decision: CONFIRM,
      attempt: new CorrectionAttempts({ mint: () => "synthetic-key-conflict" }).begin(
        TARGET,
        CONFIRM,
      ),
      csrfToken: CSRF_TOKEN,
    });

    expect(outcome).toEqual({
      kind: "idempotency_conflict",
      message: "This request key already committed a different request.",
    });
  });

  it("leaves a refusal that is not a conflict as the typed ApiError", async () => {
    stubTransport([
      () =>
        jsonResponse(
          403,
          failureBody("ACCESS_DENIED", "The request token did not match the session."),
        ),
    ]);

    const refusal = await submitCorrection({
      target: TARGET,
      decision: CONFIRM,
      attempt: new CorrectionAttempts({ mint: () => "synthetic-key-403" }).begin(
        TARGET,
        CONFIRM,
      ),
      csrfToken: CSRF_TOKEN,
    }).catch((error: unknown) => error);

    expect(refusal).toBeInstanceOf(ApiError);
    expect(refusal instanceof ApiError ? refusal.code : null).toBe("ACCESS_DENIED");
  });
});

describe("readCorrectionVersion", () => {
  it("reads the current version without a query and one exact version with it", async () => {
    const recorded = stubTransport([
      () => jsonResponse(200, successBody({ gap_id: GAP_ID, version: 4, is_current: true })),
      () =>
        jsonResponse(200, successBody({ gap_id: GAP_ID, version: 2, is_current: false })),
    ]);

    const current = await readCorrectionVersion({ journeyId: JOURNEY_ID, gapId: GAP_ID });
    const earlier = await readCorrectionVersion({
      journeyId: JOURNEY_ID,
      gapId: GAP_ID,
      version: 2,
    });

    expect(recorded.map((request) => request.url)).toEqual([
      `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/gap-review/${encodeURIComponent(GAP_ID)}`,
      `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/gap-review/${encodeURIComponent(GAP_ID)}?version=2`,
    ]);
    expect(recorded.every((request) => request.method === "GET")).toBe(true);
    expect(current.version).toBe(4);
    expect(earlier.is_current).toBe(false);
  });
});

describe("CorrectionForm", () => {
  it("labels the confirm, correct and remove decisions and states what each does", () => {
    renderForm();

    expect(isChecked(screen.getByRole("radio", { name: "Confirm as proposed" }))).toBe(true);
    expect(isChecked(screen.getByRole("radio", { name: "Correct my statement" }))).toBe(false);
    expect(isChecked(screen.getByRole("radio", { name: "Remove from my review" }))).toBe(false);
    expect(
      screen.getByRole("heading", { name: "Your review of this mapping" }),
    ).toBeDefined();
    expect(screen.getByText(SUBJECT.requirementText)).toBeDefined();
    expect(screen.getByText(SUBJECT.skillId)).toBeDefined();
    const send = screen.getByRole("button", { name: "Send this decision" });
    expect(send.getAttribute("type")).toBe("button");
    expect(isDisabled(send)).toBe(false);
  });

  it("binds every decision control to a label and keeps the mapping out of reach", () => {
    renderForm();

    for (const name of ["Confirm as proposed", "Correct my statement", "Remove from my review"]) {
      const radio = screen.getByRole("radio", { name });
      expect(radio.getAttribute("type")).toBe("radio");
    }
    expect(screen.getByLabelText("Your reason")).toBeDefined();
    // The requirement, the skill and the mapping are facts with no control, so nothing here can
    // change the mapping the decision is about.
    expect(screen.queryByRole("textbox", { name: /skill/i })).toBeNull();
    expect(screen.queryByRole("textbox", { name: /requirement/i })).toBeNull();
  });

  it("validates a correction before sending, tying each message to its control", async () => {
    const recorded = stubTransport([() => jsonResponse(200, committedBody("correct"))]);
    renderForm();

    fireEvent.click(screen.getByRole("radio", { name: "Correct my statement" }));
    fireEvent.click(screen.getByRole("button", { name: "Send this decision" }));

    expect(recorded).toHaveLength(0);
    const select = screen.getByLabelText("The statement your correction makes");
    expect(select.getAttribute("aria-invalid")).toBe("true");
    const statementError = screen.getByText("Choose the statement your correction makes.");
    expect(select.getAttribute("aria-describedby")).toContain(statementError.id);
    expect(document.activeElement).toBe(select);

    fireEvent.change(select, { target: { value: "partially_supported" } });
    fireEvent.click(screen.getByRole("button", { name: "Send this decision" }));

    expect(recorded).toHaveLength(0);
    const claimGroup = screen.getByRole("group", {
      name: "Your claims this correction rests on",
    });
    const claimError = screen.getByText(
      "Choose at least one of your own claims this correction rests on.",
    );
    expect(claimGroup.getAttribute("aria-describedby")).toContain(claimError.id);
    expect(document.activeElement).toBe(claimGroup);

    fireEvent.click(screen.getByRole("checkbox", { name: new RegExp(CLAIM_ID) }));
    fireEvent.click(screen.getByRole("button", { name: "Send this decision" }));

    expect(recorded).toHaveLength(0);
    const note = screen.getByLabelText("The change in your own words");
    expect(note.getAttribute("aria-invalid")).toBe("true");
    expect(screen.getByText("State the change in your own words.")).toBeDefined();
    expect(document.activeElement).toBe(note);

    fireEvent.change(note, { target: { value: CORRECTION.note } });
    fireEvent.click(screen.getByRole("button", { name: "Send this decision" }));

    await screen.findByRole("heading", { name: "Your decision was saved" });
    expect(recorded).toHaveLength(1);
    expect(bodyMember(recorded[0], "classification")).toBe("partially_supported");
    expect(bodyMember(recorded[0], "claim_refs")).toEqual([
      { schema_version: 1, id: CLAIM_ID, version: 2 },
    ]);
  });

  it("explains that a correction cannot be sent when no claim was offered", () => {
    renderForm({ citations: [] });

    fireEvent.click(screen.getByRole("radio", { name: "Correct my statement" }));
    fireEvent.click(screen.getByRole("button", { name: "Send this decision" }));

    expect(
      screen.getByText(
        "No self-reported claim is available to cite, so a correction cannot be saved. Confirm the mapping or remove it instead.",
      ),
    ).toBeDefined();
    expect(screen.getByText(/No self-reported claim was offered for citation/)).toBeDefined();
  });

  it("asks for confirmation before removing a mapping", async () => {
    const recorded = stubTransport([() => jsonResponse(200, committedBody("remove"))]);
    renderForm();

    fireEvent.click(screen.getByRole("radio", { name: "Remove from my review" }));
    fireEvent.change(screen.getByLabelText("Your reason"), {
      target: { value: "I have not done this work." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send this decision" }));

    expect(recorded).toHaveLength(0);
    const confirmation = screen.getByRole("checkbox", { name: /Yes, remove this mapping/ });
    expect(confirmation.getAttribute("aria-invalid")).toBe("true");
    expect(
      screen.getByText("Confirm that you want to remove this mapping from your review."),
    ).toBeDefined();
    expect(document.activeElement).toBe(confirmation);

    fireEvent.click(confirmation);
    fireEvent.click(screen.getByRole("button", { name: "Send this decision" }));

    await screen.findByRole("heading", { name: "Your decision was saved" });
    expect(bodyMember(recorded[0], "intent")).toBe("remove");
    expect(bodyMember(recorded[0], "classification")).toBeNull();
  });

  it("keeps every entered value when the displayed version is stale", async () => {
    const recorded = stubTransport([
      () =>
        conflictResponse("STALE_VERSION", "The analysis changed since you read it.", {
          expected_version: 3,
          actual_version: 4,
        }),
      () => jsonResponse(200, successBody({ gap_id: GAP_ID, version: 4, is_current: true })),
      () => jsonResponse(200, committedBody("correct", { analysisVersion: 5 })),
    ]);
    renderForm();

    fireEvent.click(screen.getByRole("radio", { name: "Correct my statement" }));
    fireEvent.change(screen.getByLabelText("The statement your correction makes"), {
      target: { value: "partially_supported" },
    });
    fireEvent.click(screen.getByRole("checkbox", { name: new RegExp(CLAIM_ID) }));
    fireEvent.change(screen.getByLabelText("The change in your own words"), {
      target: { value: CORRECTION.note },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send this decision" }));

    const stale = await screen.findByRole("alert");
    expect(stale.textContent).toContain("This form sent version 3.");
    expect(stale.textContent).toContain("The saved review is now version 4.");
    expect(bodyMember(recorded[0], "expected_version")).toBe(3);
    // Nothing re-reads on its own: the reload is the learner's explicit action.
    expect(recorded).toHaveLength(1);
    expect(valueOf(screen.getByLabelText("The change in your own words"))).toBe(CORRECTION.note);
    expect(valueOf(screen.getByLabelText("The statement your correction makes"))).toBe(
      "partially_supported",
    );
    expect(isChecked(screen.getByRole("checkbox", { name: new RegExp(CLAIM_ID) }))).toBe(true);

    fireEvent.click(screen.getByRole("button", { name: "Reload the saved review" }));

    await screen.findByText(/The saved review is version 4\./);
    expect(recorded).toHaveLength(2);
    expect(recorded[1]?.method).toBe("GET");
    expect(valueOf(screen.getByLabelText("The change in your own words"))).toBe(CORRECTION.note);

    fireEvent.click(screen.getByRole("button", { name: "Send this decision" }));

    await screen.findByRole("heading", { name: "Your decision was saved" });
    expect(recorded).toHaveLength(3);
    expect(bodyMember(recorded[2], "expected_version")).toBe(4);
    expect(recorded[2]?.headers.get("Idempotency-Key")).not.toBe(
      recorded[0]?.headers.get("Idempotency-Key"),
    );
  });

  it("shows an idempotency conflict distinctly and sends the edits as a new attempt", async () => {
    const recorded = stubTransport([
      () =>
        conflictResponse(
          "IDEMPOTENCY_CONFLICT",
          "This request key already committed a different request.",
        ),
      () => jsonResponse(200, committedBody("confirm", { analysisVersion: 4 })),
    ]);
    renderForm();

    fireEvent.change(screen.getByLabelText("Your reason"), {
      target: { value: CONFIRM.note },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send this decision" }));

    const conflict = await screen.findByRole("alert");
    expect(conflict.textContent).toContain("had already committed a different request");
    expect(conflict.textContent).toContain(
      "Sending again starts a new attempt with a new replay key.",
    );
    expect(screen.queryByText(/Nothing was saved, because the saved review moved on/)).toBeNull();
    expect(valueOf(screen.getByLabelText("Your reason"))).toBe(CONFIRM.note);

    fireEvent.click(screen.getByRole("button", { name: "Send this decision" }));

    await screen.findByRole("heading", { name: "Your decision was saved" });
    expect(recorded).toHaveLength(2);
    expect(recorded[1]?.headers.get("Idempotency-Key")).not.toBe(
      recorded[0]?.headers.get("Idempotency-Key"),
    );
    expect(bodyMember(recorded[1], "note")).toBe(CONFIRM.note);
  });

  it("reports a failure that is not a conflict, keeps the edits and retries with the same key", async () => {
    const recorded = stubTransport([
      () =>
        jsonResponse(
          503,
          failureBody("PROVIDER_UNAVAILABLE", "The review store is unavailable.", {
            retryable: true,
          }),
        ),
      () => jsonResponse(200, committedBody("confirm", { analysisVersion: 4 })),
    ]);
    renderForm();

    fireEvent.change(screen.getByLabelText("Your reason"), {
      target: { value: CONFIRM.note },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send this decision" }));

    const failed = await screen.findByRole("alert");
    expect(failed.textContent).toContain("The review store is unavailable.");
    expect(failed.textContent).toContain("PROVIDER_UNAVAILABLE");
    expect(failed.textContent).toContain("Your edits are unchanged");
    expect(valueOf(screen.getByLabelText("Your reason"))).toBe(CONFIRM.note);

    fireEvent.click(screen.getByRole("button", { name: "Send this decision" }));

    await screen.findByRole("heading", { name: "Your decision was saved" });
    expect(recorded[1]?.headers.get("Idempotency-Key")).toBe(
      recorded[0]?.headers.get("Idempotency-Key"),
    );
  });

  it("disables every control while the decision is in flight and then shows the committed result", async () => {
    let release: (response: Response) => void = () => undefined;
    const pending = new Promise<Response>((resolve) => {
      release = resolve;
    });
    stubTransport([() => pending]);
    renderForm();

    fireEvent.change(screen.getByLabelText("Your reason"), {
      target: { value: CONFIRM.note },
    });
    fireEvent.click(screen.getByRole("button", { name: "Send this decision" }));

    expect(isDisabled(screen.getByRole("button", { name: "Sending your decision" }))).toBe(true);
    expect(isDisabled(screen.getByRole("radio", { name: "Correct my statement" }))).toBe(true);
    expect(isDisabled(screen.getByLabelText("Your reason"))).toBe(true);
    expect(screen.getByRole("status").textContent).toContain(
      "Sending your decision. Your edits stay on the form.",
    );

    await act(async () => {
      release(
        jsonResponse(200, committedBody("confirm", { analysisVersion: 4, profileVersion: 3 })),
      );
    });

    expect(screen.getByRole("heading", { name: "Your decision was saved" })).toBeDefined();
    expect(screen.getByText("Reviewed analysis version")).toBeDefined();
    expect(isDisabled(screen.getByRole("button", { name: "Send this decision" }))).toBe(true);
    expect(valueOf(screen.getByLabelText("Your reason"))).toBe(CONFIRM.note);
  });

  it("adopts a version the page re-read without discarding the learner's edits", async () => {
    const recorded = stubTransport([
      () => jsonResponse(200, committedBody("confirm", { analysisVersion: 6 })),
    ]);
    const { rerender } = render(
      <CorrectionForm
        citations={CITATIONS}
        csrfToken={CSRF_TOKEN}
        subject={SUBJECT}
        target={TARGET}
      />,
    );
    fireEvent.change(screen.getByLabelText("Your reason"), {
      target: { value: CONFIRM.note },
    });

    rerender(
      <CorrectionForm
        citations={CITATIONS}
        csrfToken={CSRF_TOKEN}
        subject={SUBJECT}
        target={{ ...TARGET, expectedVersion: 5, expectedProfileVersion: 4 }}
      />,
    );

    expect(valueOf(screen.getByLabelText("Your reason"))).toBe(CONFIRM.note);
    fireEvent.click(screen.getByRole("button", { name: "Send this decision" }));

    await screen.findByRole("heading", { name: "Your decision was saved" });
    expect(bodyMember(recorded[0], "expected_version")).toBe(5);
    expect(bodyMember(recorded[0], "expected_profile_version")).toBe(4);
    expect(bodyMember(recorded[0], "note")).toBe(CONFIRM.note);
  });

  it("keeps hostile text inert in the requirement and in the learner's note", async () => {
    const hostile = '<img src=x onerror="window.__rolewardPwned = true">';
    stubTransport([
      () =>
        conflictResponse("STALE_VERSION", "The saved review moved on.", {
          expected_version: 3,
          actual_version: 4,
        }),
    ]);
    const container = renderForm({
      subject: { requirementText: hostile, skillId: SUBJECT.skillId },
    });

    fireEvent.change(screen.getByLabelText("Your reason"), { target: { value: hostile } });
    fireEvent.click(screen.getByRole("button", { name: "Send this decision" }));
    await screen.findByRole("alert");

    expect(screen.getAllByText(hostile).length).toBeGreaterThan(0);
    expect(valueOf(screen.getByLabelText("Your reason"))).toBe(hostile);
    expect(container.querySelector("img")).toBeNull();
    expect(screen.queryByRole("img")).toBeNull();
  });

  it("states no mastery, score or readiness and offers only self-reported statements", () => {
    renderForm();

    fireEvent.click(screen.getByRole("radio", { name: "Correct my statement" }));
    const statement = screen.getByLabelText("The statement your correction makes");
    const offered = Array.from(statement.querySelectorAll("option"))
      .map((option) => option.getAttribute("value"))
      .filter((value): value is string => value !== null && value !== "")
      .sort();

    expect(offered).toEqual(["confirmed_learning_gap", "partially_supported", "supported"]);
    const text = screen.getByRole("region").textContent ?? "";
    expect(text).not.toMatch(/mastered|proficiency|readiness score|hiring/i);
    expect(text).toMatch(/not an assessment/);
  });
});
