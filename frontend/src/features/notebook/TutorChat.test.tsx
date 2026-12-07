import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { TutorTurn } from "../../api/sessions";
import type { CitedSource } from "./citationSource";
import { TutorChat } from "./TutorChat";
import {
  MOCK_INTERVIEW_REQUEST,
  MOCK_INTERVIEW_SECONDS,
  WORKED_EXAMPLE_REQUEST,
} from "./tutorModes";

/**
 * Component tests for the tutor chat's two extra modes: the worked example and the timed text mock
 * interview.
 *
 * Both modes exist only because the turn payload is frozen: it can carry one message and one
 * `AssistanceLevel`, and nothing else. Every test here therefore proves the one thing the modes can
 * be held to — that the exact text the learner sees is the exact text the turn call sends, that
 * composing submits nothing, and that the countdown is presentation only. The request traffic is
 * stubbed in memory, so a test fails on the page's behaviour rather than on a network call.
 */

/** Session the conversation belongs to. */
const SESSION_ID = "session:0190f3a0-6000-7000-8000-aaaaaa000001";

/** Pinned lesson version and objective the conversation records against. */
const LESSON_VERSION = 4;
const OBJECTIVE_ID = "objective:0190f3a0-2000-7000-8000-aaaaaa000001";

/** Path of the session's turn collection and the one accepted handle it answers with. */
const TURNS_PATH = `/api/v1/sessions/${encodeURIComponent(SESSION_ID)}/turns`;
const RUN_ID = "run:0190f3a0-7000-7000-8000-aaaaaa000001";
const EVENTS_PATH = `/api/v1/operations/${encodeURIComponent(RUN_ID)}/events`;
const EXPOSURES_PATH = `/api/v1/sessions/${encodeURIComponent(SESSION_ID)}/exposures`;

/** The one committed answer the terminal frame carries. */
const COMMITTED_TEXT = "A committed synthetic answer.";

/** A cited source the lookup reports for any snapshot; the modes never read it. */
const UNLISTED: CitedSource = {
  title: "Source not listed in your notebook",
  locator: null,
  publisher: null,
  fetchedAt: null,
  accessState: null,
  reusePolicy: null,
  sourceVersion: null,
  visibility: null,
  selection: null,
  listed: false,
  snapshot: null,
};

/** One request the page sent, as the test needs to see it. */
type Recorded = {
  /** Turn submissions, in order. */
  readonly turns: { readonly body: unknown; readonly headers: Headers }[];
  /** Exposure writes, in order. */
  readonly exposures: { readonly body: unknown }[];
};

/**
 * Installs an in-memory API for the conversation's three routes.
 * @returns The recorder every assertion reads.
 */
function serve(): Recorded {
  const recorded: { turns: Recorded["turns"][number][]; exposures: Recorded["exposures"][number][] } =
    { turns: [], exposures: [] };
  const fetchStub = (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const body = typeof init?.body === "string" ? JSON.parse(init.body) : undefined;
    if (url === TURNS_PATH && method === "POST") {
      recorded.turns.push({ body, headers: new Headers(init?.headers) });
      return Promise.resolve(
        envelope(202, {
          schema_version: 1,
          run_id: RUN_ID,
          session_id: SESSION_ID,
          state: "running",
          events_path: EVENTS_PATH,
          status_path: `/api/v1/operations/${encodeURIComponent(RUN_ID)}`,
        }),
      );
    }
    if (url === EVENTS_PATH) {
      return Promise.resolve(
        new Response(
          `event: completed\ndata: ${JSON.stringify({
            schema_version: 1,
            event: "completed",
            replayed: false,
            turn: committedTurn(),
          })}\n\n`,
          { status: 200, headers: { "Content-Type": "text/event-stream" } },
        ),
      );
    }
    if (url === EXPOSURES_PATH && method === "POST") {
      recorded.exposures.push({ body });
      return Promise.resolve(
        envelope(201, {
          schema_version: 1,
          event_id: "event:0190f3a0-9100-7000-8000-aaaaaa000001",
          session_id: SESSION_ID,
          activity_id: "activity:0190f3a0-1000-7000-8000-aaaaaa000001",
          lesson_version: LESSON_VERSION,
          objective_id: OBJECTIVE_ID,
          objective_version: 2,
          kind: "solution_viewed",
          assistance: "direct_solution",
          next_attempt_assistance: "direct_solution",
          observed_at: "2026-12-03T10:01:00Z",
          replayed: false,
          resource_ids: [],
          source_ids: [],
        }),
      );
    }
    return Promise.reject(new Error(`unexpected request ${method} ${url}`));
  };
  vi.stubGlobal("fetch", fetchStub);
  return recorded;
}

/**
 * Wraps one payload in the success envelope the routes answer with.
 * @param status HTTP status the response carries.
 * @param result Payload the route publishes.
 * @returns The enveloped response.
 */
function envelope(status: number, result: unknown): Response {
  return new Response(JSON.stringify({ schema_version: 1, status: "complete", result }), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/**
 * Builds the committed turn the terminal frame carries.
 * @returns The committed tutor turn at index 2 with no citation.
 */
function committedTurn(): TutorTurn {
  return {
    schema_version: 1,
    session_id: SESSION_ID,
    index: 2,
    role: "tutor",
    text: COMMITTED_TEXT,
    assistance: "direct_solution",
    citations: [],
    manifest: {
      schema_version: 1,
      query: "synthetic retrieval query",
      retrieval_policy_version: "synthetic-policy-v1",
      passages: [],
      omissions: [],
    },
  };
}

/**
 * Renders the conversation on its own, with no router and no restored exchange.
 * @returns Nothing; the tree is read through the screen queries.
 */
function renderChat(): void {
  render(
    <TutorChat
      csrfToken="csrf-synthetic-token"
      draft={null}
      lastTurn={null}
      lessonVersion={LESSON_VERSION}
      objectiveId={OBJECTIVE_ID}
      onOpenCitation={() => undefined}
      resumed={false}
      sessionId={SESSION_ID}
      sourceOf={() => UNLISTED}
    />,
  );
}

/**
 * Opens one extra mode from the chat's compact action strip.
 *
 * The two modes are disclosures now, so a test that reads a mode's panel opens it the way a learner
 * does instead of reaching for a region that is deliberately not rendered while it is closed.
 * Opening composes nothing and sends nothing.
 * @param label Accessible name of the control that opens the mode.
 */
function openMode(label: string): void {
  const control = screen.getByRole("button", { name: label });
  expect(control.getAttribute("aria-expanded")).toBe("false");
  fireEvent.click(control);
  expect(control.getAttribute("aria-expanded")).toBe("true");
}

/**
 * Reads the message box the modes compose into.
 * @returns The composer textarea element.
 */
function composer(): HTMLTextAreaElement {
  return screen.getByLabelText("Your message") as HTMLTextAreaElement;
}

/**
 * Reads the conversation's single status region.
 * @returns Its normalised text.
 */
function statusText(): string {
  return (screen.getByRole("status").textContent ?? "").replace(/\s+/g, " ").trim();
}

/**
 * Reads the help text that describes the message box.
 * @returns The text named by the composer's `aria-describedby`, whitespace normalised.
 */
function composerHelp(): string {
  const describedBy = composer().getAttribute("aria-describedby");
  const element = describedBy === null ? null : document.getElementById(describedBy);
  return (element?.textContent ?? "").replace(/\s+/g, " ").trim();
}

/**
 * Reads the sentence the mock interview shows about its countdown.
 * @returns The countdown value as rendered.
 */
function countdownText(): string {
  const panel = screen.getByRole("region", { name: "Timed text mock interview" });
  const match = (panel.textContent ?? "").match(/Countdown: (.+?) State:/);
  return (match?.[1] ?? "").replace(/\s+/g, " ").trim();
}

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(() => Promise.reject(new Error("no request expected"))));
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("worked example", () => {
  it("puts the exact request in the composer and sends that text with the direct solution", async () => {
    const recorded = serve();
    renderChat();
    openMode("Show the worked example");

    // The control shows the whole message before anything is composed, character for character.
    const panel = screen.getByRole("region", { name: "Worked example" });
    expect((panel.textContent ?? "").replace(/\s+/g, " ")).toContain(WORKED_EXAMPLE_REQUEST);
    expect(recorded.turns).toHaveLength(0);

    fireEvent.click(
      screen.getByRole("button", { name: "Put the worked-example request in your message box" }),
    );

    // Composing wrote the message and armed the direct solution; it submitted nothing.
    expect(composer().value).toBe(WORKED_EXAMPLE_REQUEST);
    expect(recorded.turns).toHaveLength(0);
    expect(
      screen.getByRole("button", { name: "Show the direct solution" }).getAttribute("aria-pressed"),
    ).toBe("true");
    expect(statusText()).toContain("Nothing has been sent");
    expect(statusText()).toContain("direct solution is armed");

    fireEvent.click(screen.getByRole("button", { name: "Send your message" }));
    await vi.waitFor(() => expect(recorded.turns).toHaveLength(1));

    // The turn carried exactly the visible text and the assistance the control armed.
    expect(recorded.turns[0]?.body).toMatchObject({
      message: WORKED_EXAMPLE_REQUEST,
      requested_assistance: "direct_solution",
    });
    // The committed turn is in the transcript, and the assistance the server recorded is what it
    // shows; the countdown never appears in a message.
    const conversation = screen.getByRole("region", { name: "Tutor conversation" });
    await vi.waitFor(() => expect(conversation.textContent).toContain(COMMITTED_TEXT));
    expect(conversation.textContent).toContain("direct_solution");
    expect(JSON.stringify(recorded.turns[0]?.body)).not.toContain("countdown");
    await vi.waitFor(() => expect(recorded.exposures).toHaveLength(1));
    expect(recorded.exposures[0]?.body).toMatchObject({ kind: "solution_viewed" });
  });

  it("refuses to overwrite a message the learner already wrote", () => {
    serve();
    renderChat();
    openMode("Show the worked example");
    fireEvent.change(composer(), { target: { value: "A message I wrote myself." } });

    expect(
      screen
        .getByRole("button", { name: "Put the worked-example request in your message box" })
        .hasAttribute("disabled"),
    ).toBe(true);
    expect(composer().value).toBe("A message I wrote myself.");
    expect(
      screen.getByRole("region", { name: "Worked example" }).textContent,
    ).toContain("already holds text");
  });

  it("stops calling the message the control's own text once the learner edits it", () => {
    serve();
    renderChat();
    openMode("Show the worked example");
    fireEvent.click(
      screen.getByRole("button", { name: "Put the worked-example request in your message box" }),
    );
    // The composer's help text names the mode only while the box holds that control's exact text.
    expect(composerHelp()).toContain("character for character");

    fireEvent.change(composer(), {
      target: { value: `${WORKED_EXAMPLE_REQUEST} And one more thing.` },
    });
    expect(composerHelp()).not.toContain("character for character");
    expect(composer().value).toContain("And one more thing.");
  });
});

describe("timed text mock interview", () => {
  it("starts the countdown, ticks it down and stops without submitting anything", () => {
    vi.useFakeTimers();
    const recorded = serve();
    renderChat();
    openMode("Show the mock interview");
    const panel = screen.getByRole("region", { name: "Timed text mock interview" });
    const start = screen.getByRole("button", { name: "Start the mock interview" });
    const stop = screen.getByRole("button", { name: "Stop the mock interview" });
    expect(stop.hasAttribute("disabled")).toBe(true);
    // The idle countdown shows the length one mock runs for, and the badge says nothing runs yet.
    expect(countdownText()).toBe("5:00");
    expect(panel.textContent).toContain("idle");

    fireEvent.click(start);
    expect(countdownText()).toBe("5:00");
    expect(stop.hasAttribute("disabled")).toBe(false);
    expect(start.hasAttribute("disabled")).toBe(true);
    expect((panel.textContent ?? "")).toContain("running");
    // Starting is presentation only: no turn was submitted and the message box is untouched.
    expect(recorded.turns).toHaveLength(0);
    expect(composer().value).toBe("");
    expect(statusText()).toContain("presentation only");

    act(() => {
      vi.advanceTimersByTime(1_000);
    });
    expect(countdownText()).toBe("4:59");
    // A tick announces nothing; only the three phase changes do.
    act(() => {
      vi.advanceTimersByTime(1_000);
    });
    expect(countdownText()).toBe("4:58");
    expect(statusText()).not.toContain("4:58");

    fireEvent.click(stop);
    expect(countdownText()).toBe("4:58");
    expect((panel.textContent ?? "")).toContain("stopped");
    expect(stop.hasAttribute("disabled")).toBe(true);
    expect(statusText()).toContain("was stopped with 4:58 left");
    // Stopping submitted nothing at all: the clock is never authority.
    expect(recorded.turns).toHaveLength(0);
    expect(recorded.exposures).toHaveLength(0);
    expect(composer().value).toBe("");

    // A stopped clock does not tick any further.
    act(() => {
      vi.advanceTimersByTime(5_000);
    });
    expect(countdownText()).toBe("4:58");
  });

  it("ends the mock when the countdown runs out, submitting nothing", () => {
    vi.useFakeTimers();
    const recorded = serve();
    renderChat();
    openMode("Show the mock interview");
    fireEvent.click(screen.getByRole("button", { name: "Start the mock interview" }));
    act(() => {
      vi.advanceTimersByTime(MOCK_INTERVIEW_SECONDS * 1_000);
    });
    const panel = screen.getByRole("region", { name: "Timed text mock interview" });
    expect((panel.textContent ?? "")).toContain("expired");
    expect(
      screen.getByRole("button", { name: "Stop the mock interview" }).hasAttribute("disabled"),
    ).toBe(true);
    expect(statusText()).toContain("ran out of time and ended");
    expect(statusText()).toContain("Nothing was submitted");
    expect(recorded.turns).toHaveLength(0);
    expect(composer().value).toBe("");
  });

  it("composes the question request without sending it and without arming assistance", async () => {
    const recorded = serve();
    renderChat();
    openMode("Show the mock interview");
    fireEvent.click(
      screen.getByRole("button", { name: "Put the mock-question request in the message box" }),
    );

    expect(composer().value).toBe(MOCK_INTERVIEW_REQUEST);
    expect(recorded.turns).toHaveLength(0);
    expect(
      screen.getByRole("button", { name: "Ask for a hint" }).getAttribute("aria-pressed"),
    ).toBe("false");
    expect(
      screen.getByRole("button", { name: "Show the direct solution" }).getAttribute("aria-pressed"),
    ).toBe("false");

    fireEvent.click(screen.getByRole("button", { name: "Send your message" }));
    await vi.waitFor(() => expect(recorded.turns).toHaveLength(1));
    expect(recorded.turns[0]?.body).toMatchObject({
      message: MOCK_INTERVIEW_REQUEST,
      requested_assistance: "unassisted",
    });

    // The sent text is the learner's own message, and the countdown is not part of it.
    expect(JSON.stringify(recorded.turns[0]?.body)).not.toContain("countdown");
  });

  it("offers the question request only while the message box is empty", () => {
    serve();
    renderChat();
    openMode("Show the mock interview");
    fireEvent.change(composer(), { target: { value: "Half an answer I am drafting." } });
    expect(
      screen
        .getByRole("button", { name: "Put the mock-question request in the message box" })
        .hasAttribute("disabled"),
    ).toBe(true);
    expect(composer().value).toBe("Half an answer I am drafting.");
  });
});
