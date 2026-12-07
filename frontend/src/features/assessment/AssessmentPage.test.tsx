/**
 * Assessment page tests.
 *
 * Every value here is synthetic: the identifiers are invented, the rubric and response describe an
 * invented technical explanation, and the model and prompt names are placeholders. The stubs answer
 * the four assessment routes in the envelope shapes the contract publishes and keep the state a real
 * server would keep, so an assertion is about the page's behaviour rather than a hand-built document.
 *
 * The claims these tests make are the card's acceptance criteria: the whole rubric before typing, a
 * bounded form with the attempt context and the assistance choice, four distinct explicit outcomes
 * with their own rationale and response slice, no aggregate verdict, the frozen material beside the
 * judgement with a refusal when it disagrees, a retry that keeps the previous judgement until the new
 * assessment returns and a new replay key for a new attempt, a review filed at the derived version
 * with both versions on a stale refusal and an explicit reload, a judgement that stays readable when
 * the review list cannot be read, one key per logical request with nothing in storage, and states
 * announced through the page's live region and focus.
 */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { RouterProvider, createMemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppProviders } from "../../app/providers";
import type { StubbedRequest } from "../../test/apiStubs";
import {
  failureBody,
  jsonResponse,
  metaResponse,
  sessionResponse,
  stubFetch,
  successBody,
} from "../../test/apiStubs";
import type { components } from "../../api/generated";
import type {
  AssistanceLevel,
  Attempt,
  AttemptFeedback,
  CriterionResult,
  Evaluation,
  EvaluationReview,
} from "../../api/assessment";
import { SessionProvider } from "../auth/SessionProvider";
import { AssessmentPage } from "./AssessmentPage";
import type { AssessmentTarget } from "./assessmentTarget";

/** Rubric criterion as the generated contract publishes it. */
type RubricCriterion = components["schemas"]["RubricCriterion"];

/** Synthetic journey the target and every request path scope. */
const JOURNEY_ID = "journey:0190f3a0-0000-7000-8000-abcdefabcdef";

/** Synthetic activity the attempt answers. */
const ACTIVITY_ID = "activity:0190f3a0-1000-7000-8000-abcdefabcdef";

/** Synthetic session the attempt was written in. */
const SESSION_ID = "session:0190f3a0-2000-7000-8000-abcdefabcdef";

/** Synthetic frozen pack the lesson was materialised from. */
const PACK_ID = "pack:0190f3a0-3000-7000-8000-abcdefabcdef";

/** Synthetic rubric record the page judges against. */
const RUBRIC_ID = "rubric:explain-a-decision";

/** Rubric revision frozen before the learner writes. */
const RUBRIC_VERSION = "2026-12-01.1";

/** Lesson version frozen before the learner writes. */
const LESSON_VERSION = 3;

/** Attempt identifier the first successful submission commits. */
const ATTEMPT_ID = "attempt:0190f3a0-5000-7000-8000-abcdefabcdef";

/** Attempt identifier the second successful submission commits. */
const SECOND_ATTEMPT_ID = "attempt:0190f3a0-6000-7000-8000-abcdefabcdef";

/** Judgement identifier the first assessment commits. */
const EVALUATION_ID = "evaluation:0190f3a0-7000-7000-8000-abcdefabcdef";

/** Judgement identifier the second assessment commits. */
const SECOND_EVALUATION_ID = "evaluation:0190f3a0-8000-7000-8000-abcdefabcdef";

/** Judgement identifier a correction's superseding evaluation carries. */
const SUPERSEDING_EVALUATION_ID = "evaluation:0190f3a0-9000-7000-8000-abcdefabcdef";

/** Operation run identifier recorded in each judgement's provenance. */
const ASSESSMENT_RUN_ID = "run:0190f3a0-a000-7000-8000-abcdefabcdef";

/** Submission run identifier the attempt envelope names. */
const SUBMISSION_RUN_ID = "run:0190f3a0-b000-7000-8000-abcdefabcdef";

/** Review run identifier the filing envelope names. */
const REVIEW_RUN_ID = "run:0190f3a0-c000-7000-8000-abcdefabcdef";

/** UUID shape a replay key must have; the server accepts any URL-safe identifier of that length. */
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** The response the learner writes, with one exact slice for every criterion. */
const RESPONSE_TEXT =
  "First, I stated the goal of the change. Second, I chose the queue over direct writes and said " +
  "what it costs. Third, I gave one measured example from the test run. Fourth, I named the limit " +
  "of the test: it covers one writer only.";

/** First criterion: the goal the decision serves. */
const GOAL_CRITERION = {
  schema_version: 1,
  id: "rubric:state-the-goal",
  statement: "State the goal the decision serves.",
  observable_evidence: "One sentence naming the outcome the change is for, before the choice.",
  required: true,
  critical: false,
} satisfies RubricCriterion;

/** Second criterion: the trade-off, required and critical. */
const TRADEOFF_CRITERION = {
  schema_version: 1,
  id: "rubric:explain-the-trade-off",
  statement: "Explain the trade-off the choice accepts.",
  observable_evidence: "One sentence naming what the alternative would have cost.",
  required: true,
  critical: true,
} satisfies RubricCriterion;

/** Third criterion: a measured example, optional and not critical. */
const EXAMPLE_CRITERION = {
  schema_version: 1,
  id: "rubric:measure-the-outcome",
  statement: "Support the choice with a measured example.",
  observable_evidence: "A described observation with a value and the condition it was taken under.",
  required: false,
  critical: false,
} satisfies RubricCriterion;

/** Fourth criterion: the limit of what was shown. */
const LIMIT_CRITERION = {
  schema_version: 1,
  id: "rubric:state-a-limit",
  statement: "State one limit of what was shown.",
  observable_evidence: "One sentence naming a condition the work does not cover.",
  required: false,
  critical: false,
} satisfies RubricCriterion;

/** The frozen rubric the target carries, in the order the page renders it. */
const CRITERIA = [GOAL_CRITERION, TRADEOFF_CRITERION, EXAMPLE_CRITERION, LIMIT_CRITERION];

/** The target a lesson writes when it opens the assessment step. */
const TARGET: AssessmentTarget = {
  journeyId: JOURNEY_ID,
  activityId: ACTIVITY_ID,
  sessionId: SESSION_ID,
  lessonVersion: LESSON_VERSION,
  pack: { packId: PACK_ID, version: 2 },
  rubric: { id: RUBRIC_ID, version: RUBRIC_VERSION, criteria: CRITERIA },
};

/**
 * Builds one response excerpt from the synthetic response, so the offsets are real slices.
 * @param text Exact response text the judgement points at.
 * @returns The published excerpt with its zero-based, end-exclusive offsets.
 */
function excerptOf(text: string): components["schemas"]["ResponseExcerpt"] {
  const start = RESPONSE_TEXT.indexOf(text);
  if (start < 0) {
    throw new Error(`the synthetic response does not contain "${text}"`);
  }
  return { schema_version: 1, start, end: start + text.length, excerpt: text };
}

/** One result per criterion, covering the four explicit outcomes. */
const CRITERION_RESULTS: CriterionResult[] = [
  {
    schema_version: 1,
    criterion_id: GOAL_CRITERION.id,
    outcome: "met",
    rationale: "You stated the goal before the choice, so the criterion is met.",
    response_excerpt: excerptOf("I stated the goal of the change"),
  },
  {
    schema_version: 1,
    criterion_id: TRADEOFF_CRITERION.id,
    outcome: "partially_met",
    rationale: "The trade-off is named but not weighed against the alternative.",
    response_excerpt: excerptOf("I chose the queue over direct writes"),
  },
  {
    schema_version: 1,
    criterion_id: EXAMPLE_CRITERION.id,
    outcome: "not_met",
    rationale: "An example is described but no measurement is given.",
    response_excerpt: excerptOf("I gave one measured example from the test run"),
  },
  {
    schema_version: 1,
    criterion_id: LIMIT_CRITERION.id,
    outcome: "insufficient_evidence",
    rationale: "The limit is named without saying what the test did not cover, so nothing can be judged.",
    response_excerpt: excerptOf("it covers one writer only"),
  },
];

/** Feedback paragraph of the first judgement, with Markdown so the sanitised renderer is proved. */
const JUDGEMENT_ONE =
  "Attempt one: **the trade-off was named** and the goal was clear. The measurement is still missing.";

/** Feedback paragraph of the second judgement, distinct so a replacement is observable. */
const JUDGEMENT_TWO =
  "Attempt two: **the measurement is still missing** and the goal stayed clear. The limit is vague.";

/** The dispute the server already lists on a later read. */
const DISPUTE_REVIEW: EvaluationReview = {
  schema_version: 1,
  evaluation_id: EVALUATION_ID,
  attempt_id: ATTEMPT_ID,
  kind: "dispute",
  rationale: "I dispute the missing measurement: the example was measured in the test run.",
  material: true,
  requested_at: "2026-12-05T13:00:00Z",
  superseding_evaluation_id: null,
};

/** One JSON object parsed from a request body, typed for member access in assertions. */
type JsonBody = Record<string, unknown>;

/** The requests one test observed, in the order the page sent them. */
type Recorder = {
  readonly submissions: StubbedRequest[];
  readonly assessments: StubbedRequest[];
  readonly feedbackReads: StubbedRequest[];
  readonly filings: StubbedRequest[];
};

/** Test answers that replace the default ones for one route. */
type Answers = {
  readonly submit?: (request: StubbedRequest) => Response | Promise<Response>;
  readonly assess?: (request: StubbedRequest) => Response | Promise<Response>;
  readonly feedback?: (request: StubbedRequest) => Response | Promise<Response>;
  readonly review?: (request: StubbedRequest) => Response | Promise<Response>;
};

/**
 * Reads one recorded request body as an object.
 * @param request Recorded request, or `undefined` when nothing was recorded.
 * @returns The body, typed for member access.
 */
function bodyOf(request: StubbedRequest | undefined): JsonBody {
  if (request === undefined) {
    throw new Error("no request was recorded");
  }
  const body = request.body;
  if (typeof body !== "object" || body === null || Array.isArray(body)) {
    throw new Error("the request did not carry a JSON object body");
  }
  return body as JsonBody;
}

/**
 * Reads one string member of a parsed body, refusing anything that is not a string.
 * @param body Parsed request body.
 * @param key Member name.
 * @returns The string the request carried.
 */
function stringMember(body: JsonBody, key: string): string {
  const value = body[key];
  if (typeof value !== "string") {
    throw new Error(`the request body member ${key} was not a string`);
  }
  return value;
}

/**
 * Reads a string member without asserting its presence, for an optional value.
 * @param value Untrusted member.
 * @returns The string, or the empty string when the member was not one.
 */
function stringOf(value: unknown): string {
  return typeof value === "string" ? value : "";
}

/**
 * Reads the assistance level one submission carried.
 * @param body Parsed submission body.
 * @returns The level, falling back to the fixture default when the member is absent.
 */
function assistanceOf(body: JsonBody): AssistanceLevel {
  const value = body.assistance;
  if (
    value === "unassisted" ||
    value === "hints" ||
    value === "direct_solution" ||
    value === "unknown"
  ) {
    return value;
  }
  return "unassisted";
}

/**
 * Reads the attempt identifier from one assessment or feedback path.
 * @param url Requested path, ending in `/assessment` or `/feedback`.
 * @returns The decoded attempt identifier.
 */
function attemptIdOf(url: string): string {
  const segment = url.split("/").at(-2);
  return segment === undefined ? "" : decodeURIComponent(segment);
}

/**
 * Builds one stored attempt derived from the submitted body.
 * @param attemptId Identifier the receipt names.
 * @param response Submitted text.
 * @param assistance Submitted assistance level.
 * @param overrides Members to replace, such as a different lesson version.
 * @returns The attempt document the routes publish.
 */
function attemptDocument(
  attemptId: string,
  response: string,
  assistance: AssistanceLevel,
  overrides: Partial<Attempt> = {},
): Attempt {
  return {
    schema_version: 1,
    id: attemptId,
    activity_id: ACTIVITY_ID,
    session_id: SESSION_ID,
    lesson_version: LESSON_VERSION,
    rubric_id: RUBRIC_ID,
    rubric_version: RUBRIC_VERSION,
    attempt_number: attemptId === SECOND_ATTEMPT_ID ? 2 : 1,
    response,
    assistance,
    submitted_at: "2026-12-05T11:30:00Z",
    ...overrides,
  };
}

/**
 * Builds one judgement for the attempt a path names.
 * @param attemptId Attempt the judgement belongs to.
 * @param feedback Feedback paragraph, with Markdown when the caller wants the renderer proved.
 * @param overrides Members to replace, such as a superseding identifier.
 * @returns The evaluation document the assessment and feedback routes publish.
 */
function evaluationDocument(
  attemptId: string,
  feedback: string,
  overrides: Partial<Evaluation> = {},
): Evaluation {
  return {
    schema_version: 1,
    id: attemptId === SECOND_ATTEMPT_ID ? SECOND_EVALUATION_ID : EVALUATION_ID,
    attempt_id: attemptId,
    activity_id: ACTIVITY_ID,
    rubric_id: RUBRIC_ID,
    rubric_version: RUBRIC_VERSION,
    criterion_results: CRITERION_RESULTS,
    aggregate: "partially_met",
    observation_ids: [],
    feedback,
    provenance: {
      schema_version: 1,
      model: "scripted-assessor",
      prompt_version: "assessor/v1",
      run_id: ASSESSMENT_RUN_ID,
    },
    evaluated_at: "2026-12-05T12:00:00Z",
    ...overrides,
  };
}

/**
 * Builds the judgement that stands for one attempt.
 * @param attemptId Attempt the judgement belongs to.
 * @returns The judgement with that attempt's feedback paragraph.
 */
function evaluationOf(attemptId: string): Evaluation {
  return evaluationDocument(
    attemptId,
    attemptId === SECOND_ATTEMPT_ID ? JUDGEMENT_TWO : JUDGEMENT_ONE,
  );
}

/**
 * Builds the attempt submission envelope from the request body.
 * @param request Recorded submission request.
 * @param attemptId Identifier this submission commits.
 * @returns The response the attempt route publishes.
 */
function submissionDocument(request: StubbedRequest, attemptId: string): Response {
  const body = bodyOf(request);
  const assistance = assistanceOf(body);
  return jsonResponse(
    201,
    successBody({
      schema_version: 1,
      run_id: SUBMISSION_RUN_ID,
      attempt: attemptDocument(attemptId, stringMember(body, "response"), assistance),
      method: "written_explanation",
      assistance: assistance === "unassisted" ? "none" : "assisted",
      replayed: false,
    }),
  );
}

/**
 * Builds the assessment envelope for the attempt a path names.
 * @param request Recorded assessment request.
 * @returns The response the assessment route publishes.
 */
function assessmentDocument(request: StubbedRequest): Response {
  const attemptId = attemptIdOf(request.url);
  return jsonResponse(
    200,
    successBody({ schema_version: 1, run_id: ASSESSMENT_RUN_ID, evaluation: evaluationOf(attemptId) }),
  );
}

/**
 * Builds the feedback document for the attempt a path names.
 * @param request Recorded feedback request.
 * @param submissionBody The submission body the stored attempt was built from.
 * @param reviews Reviews the server already lists.
 * @returns The response the feedback route publishes.
 */
function feedbackDocument(
  request: StubbedRequest,
  submissionBody: JsonBody | null,
  reviews: readonly EvaluationReview[] = [],
): Response {
  const attemptId = attemptIdOf(request.url);
  const responseText =
    submissionBody === null ? RESPONSE_TEXT : stringOf(submissionBody.response);
  const assistance = submissionBody === null ? "unassisted" : assistanceOf(submissionBody);
  const document: AttemptFeedback = {
    schema_version: 1,
    attempt: attemptDocument(attemptId, responseText, assistance),
    method: "written_explanation",
    assistance: assistance === "unassisted" ? "none" : "assisted",
    evaluation: evaluationOf(attemptId),
    reviews: [...reviews],
  };
  return jsonResponse(200, successBody(document));
}

/**
 * Builds the filing envelope from the review the request carried.
 * @param request Recorded filing request.
 * @param options Superseding judgement the filing kept, when a correction produced one.
 * @returns The response the review route publishes.
 */
function filingDocument(
  request: StubbedRequest,
  options: { readonly superseding?: Evaluation | null } = {},
): Response {
  const body = bodyOf(request);
  const superseding = options.superseding ?? null;
  return jsonResponse(
    200,
    successBody({
      schema_version: 1,
      run_id: REVIEW_RUN_ID,
      replayed: false,
      review: {
        schema_version: 1,
        evaluation_id: EVALUATION_ID,
        attempt_id: ATTEMPT_ID,
        kind: body.kind === "correction" ? "correction" : "dispute",
        material: body.material === true,
        rationale: stringMember(body, "rationale"),
        requested_at: "2026-12-05T14:00:00Z",
        superseding_evaluation_id: superseding === null ? null : superseding.id,
      },
      superseding_evaluation: superseding,
    }),
  );
}

/**
 * Builds one recorded request from the fetch arguments.
 * @param url Requested path.
 * @param method Upper-case method.
 * @param init Fetch options, when the caller passed any.
 * @returns The request as the assertions need to see it.
 */
function stubbedRequest(
  url: string,
  method: string,
  init: RequestInit | undefined,
): StubbedRequest {
  const rawBody = init?.body;
  return {
    url,
    method,
    body: typeof rawBody === "string" ? JSON.parse(rawBody) : undefined,
    headers: new Headers(init?.headers),
  };
}

/**
 * Installs one in-memory assessment server as the page's fetch implementation.
 *
 * The static routes (build metadata and the session the provider reads) come from the shared stub
 * table; the four assessment routes are matched by the journey prefix and their suffix, so a second
 * attempt's new identifier is answered without a second stub. An unmatched request rejects like a
 * dropped connection, so a page asking for an undescribed route shows its failure state instead of
 * silently receiving an answer meant for another route.
 * @param answers Responses to use instead of the happy-path ones.
 * @returns The requests the page sent, for the test's assertions.
 */
function serve(answers: Answers = {}): Recorder {
  const recorder: Recorder = {
    submissions: [],
    assessments: [],
    feedbackReads: [],
    filings: [],
  };
  const prefix = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}`;
  let submissionBody: JsonBody | null = null;
  let submissionSerial = 0;
  const delegate: typeof fetch = stubFetch([
    { path: "/api/v1/meta", respond: metaResponse },
    { path: "/api/v1/auth/session", respond: () => sessionResponse() },
  ]);
  vi.stubGlobal(
    "fetch",
    (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (method === "POST" && url === `${prefix}/attempts`) {
        const request = stubbedRequest(url, method, init);
        recorder.submissions.push(request);
        submissionBody = bodyOf(request);
        const attemptId = submissionSerial === 0 ? ATTEMPT_ID : SECOND_ATTEMPT_ID;
        submissionSerial += 1;
        return Promise.resolve(
          answers.submit === undefined
            ? submissionDocument(request, attemptId)
            : answers.submit(request),
        );
      }
      if (method === "POST" && url.endsWith("/assessment")) {
        const request = stubbedRequest(url, method, init);
        recorder.assessments.push(request);
        return Promise.resolve(
          answers.assess === undefined ? assessmentDocument(request) : answers.assess(request),
        );
      }
      if (method === "GET" && url.endsWith("/feedback")) {
        const request = stubbedRequest(url, method, init);
        recorder.feedbackReads.push(request);
        return Promise.resolve(
          answers.feedback === undefined
            ? feedbackDocument(request, submissionBody)
            : answers.feedback(request),
        );
      }
      if (method === "POST" && url.endsWith("/reviews")) {
        const request = stubbedRequest(url, method, init);
        recorder.filings.push(request);
        return Promise.resolve(
          answers.review === undefined ? filingDocument(request) : answers.review(request),
        );
      }
      return delegate(input, init);
    },
  );
  return recorder;
}

/**
 * Mounts the page on a memory history carrying the target state the lesson would pass.
 * @param state The router entry's `state`, still untrusted.
 */
function renderAssessment(state: unknown): void {
  const router = createMemoryRouter(
    [
      { path: "/assessment", element: <AssessmentPage /> },
      { path: "/journey", element: <p>Your journey</p> },
      { path: "/signin", element: <p>Sign in</p> },
    ],
    { initialEntries: [{ pathname: "/assessment", state }] },
  );
  render(
    <AppProviders>
      <SessionProvider>
        <RouterProvider router={router} />
      </SessionProvider>
    </AppProviders>,
  );
}

/**
 * Waits for one of the page's live regions to announce a sentence.
 * @param pattern Text the announcement must contain.
 */
async function expectAnnouncement(pattern: RegExp): Promise<void> {
  await waitFor(() => {
    const statuses = screen.getAllByRole("status").map((element) => element.textContent ?? "");
    expect(statuses.some((text) => pattern.test(text))).toBe(true);
  });
}

/**
 * Builds a promise the test releases when it wants one held answer to settle.
 * @returns The held promise and the function that releases it.
 */
function deferred(): { readonly promise: Promise<void>; readonly release: () => void } {
  let settle: () => void = () => undefined;
  const promise = new Promise<void>((resolve) => {
    settle = resolve;
  });
  return { promise, release: () => settle() };
}

/**
 * Reads the value of one form control the test looked up by its label.
 * @param element Control the test looked up.
 * @returns The control's value, or the empty string for an element without one.
 */
function valueOf(element: HTMLElement): string {
  if (
    element instanceof HTMLTextAreaElement ||
    element instanceof HTMLInputElement ||
    element instanceof HTMLSelectElement
  ) {
    return element.value;
  }
  return "";
}

/**
 * Types one response and chooses the unassisted level, leaving the form ready to submit.
 * @param response Text the learner writes.
 */
function fillResponse(response: string): void {
  fireEvent.change(screen.getByRole("textbox", { name: "Your response" }), { target: { value: response } });
  fireEvent.change(screen.getByRole("combobox", { name: "Assistance you received" }), {
    target: { value: "unassisted" },
  });
}

/**
 * Clicks the one submit control the response form offers.
 */
function submitAttempt(): void {
  fireEvent.click(screen.getByRole("button", { name: "Submit this attempt" }));
}

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
  window.sessionStorage.clear();
});

describe("AssessmentPage", () => {
  it("shows the whole rubric before submission and judges one attempt from the published values", async () => {
    // Arrange
    const recorder = serve();
    renderAssessment(TARGET);

    // Act: the page renders its one top-level heading and the frozen material.
    await screen.findByRole("heading", { level: 1, name: "Assess your work" });
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    const targetRegion = screen.getByRole("region", {
      name: "The frozen material this attempt is judged against",
    });
    const rubric = screen.getByRole("region", {
      name: "The rubric your response is judged against",
    });
    const form = screen.getByRole("region", { name: "Your response" });

    // Assert: the rubric comes before the form, carries every statement, evidence and both flags.
    expect(
      rubric.compareDocumentPosition(form) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    for (const criterion of CRITERIA) {
      expect(within(rubric).getByRole("heading", { name: criterion.statement })).toBeDefined();
      expect(rubric.textContent).toContain(criterion.observable_evidence);
      expect(rubric.textContent).toContain(criterion.id);
    }
    expect(rubric.textContent).toContain("Yes: this criterion must be met.");
    expect(rubric.textContent).toContain(
      "Yes: failing this criterion fails the whole assessment whatever else is met.",
    );
    expect(rubric.textContent).toContain("No: this criterion is not required.");
    expect(targetRegion.textContent).toContain(String(LESSON_VERSION));
    expect(targetRegion.textContent).toContain(PACK_ID);
    expect(targetRegion.textContent).toContain(RUBRIC_ID);
    expect(targetRegion.textContent).toContain(RUBRIC_VERSION);

    // Assert: the attempt context and both labelled controls exist; no length ceiling is invented.
    expect(within(form).getByText("Attempt 1")).toBeDefined();
    expect(form.textContent).toContain("the next ordinal for this activity");
    const response = screen.getByRole("textbox", { name: "Your response" });
    expect(response instanceof HTMLTextAreaElement).toBe(true);
    expect(response.hasAttribute("maxlength")).toBe(false);
    expect(form.textContent).toContain("sets no length limit of its own");

    // Act: submit an incomplete form, which is refused before any request is made.
    submitAttempt();
    expect(screen.getByText("Write your response before submitting.")).toBeDefined();
    await waitFor(() => {
      expect(document.activeElement).toBe(response);
    });
    expect(recorder.submissions).toHaveLength(0);

    // Act: fill the response only, then submit again; the assistance choice is the next gap.
    fireEvent.change(response, { target: { value: RESPONSE_TEXT } });
    submitAttempt();
    expect(screen.getByText("Choose how much assistance you received.")).toBeDefined();
    await waitFor(() => {
      expect(document.activeElement).toBe(screen.getByRole("combobox", { name: "Assistance you received" }));
    });
    expect(recorder.submissions).toHaveLength(0);
    expect(valueOf(response)).toBe(RESPONSE_TEXT);

    // Act: complete the form and submit one attempt.
    fireEvent.change(screen.getByRole("combobox", { name: "Assistance you received" }), {
      target: { value: "unassisted" },
    });
    submitAttempt();

    // Assert: the judgement renders the values the routes published.
    const judgement = await screen.findByRole("region", {
      name: "The judgement of this attempt",
    });
    const badges = (
      ["met", "partially_met", "not_met", "insufficient_evidence"] as const
    ).map((outcome) => {
      const badge = judgement.querySelector(`[data-outcome="${outcome}"]`);
      if (badge === null) {
        throw new Error(`no published outcome badge for ${outcome}`);
      }
      return badge;
    });
    expect(badges.map((badge) => badge.textContent)).toEqual([
      "Met",
      "Partially met",
      "Not met",
      "Insufficient evidence",
    ]);
    // Four visually distinct treatments: the class names the module applies are pairwise different.
    expect(new Set(badges.map((badge) => badge.className)).size).toBe(4);
    expect(judgement.textContent).toContain(
      "The trade-off is named but not weighed against the alternative.",
    );
    expect(judgement.textContent).toContain("I chose the queue over direct writes");
    expect(judgement.textContent).toContain("characters");
    expect(judgement.querySelectorAll("[data-outcome]")).toHaveLength(4);
    // The feedback paragraph is Markdown, rendered through the sanitised view.
    const strong = screen.getByText("the trade-off was named");
    expect(strong.tagName).toBe("STRONG");
    // The aggregate is not presented as a verdict, and no percentage or score is invented.
    expect(within(judgement).queryByText("Aggregate")).toBeNull();
    expect(within(judgement).queryByText("Overall")).toBeNull();
    expect(screen.getByRole("region", { name: "Assess your work" }).textContent).not.toContain("%");

    // Assert: the frozen material is named with the judgement.
    const material = screen.getByRole("region", {
      name: "The material this attempt is frozen against",
    });
    expect(within(material).getByText(String(LESSON_VERSION))).toBeDefined();
    expect(material.textContent).toContain(RUBRIC_ID);
    expect(material.textContent).toContain(RUBRIC_VERSION);
    expect(material.textContent).toContain(
      "Written explanation: reasoning judged against the rubric",
    );
    expect(material.textContent).toContain("None: the answer was recorded as unassisted");

    // Assert: one attempt was submitted and assessed, each with the session token and its own key.
    expect(recorder.submissions).toHaveLength(1);
    expect(recorder.assessments).toHaveLength(1);
    expect(recorder.feedbackReads).toHaveLength(1);
    const submission = recorder.submissions[0];
    const assessment = recorder.assessments[0];
    expect(submission?.headers.get("X-CSRF-Token")).toBe("csrf-synthetic-token");
    const submissionKey = submission?.headers.get("Idempotency-Key") ?? "";
    const assessmentKey = assessment?.headers.get("Idempotency-Key") ?? "";
    expect(UUID_PATTERN.test(submissionKey)).toBe(true);
    expect(UUID_PATTERN.test(assessmentKey)).toBe(true);
    expect(submissionKey).not.toBe(assessmentKey);
    const submitted = bodyOf(submission);
    expect(submitted.activity_id).toBe(ACTIVITY_ID);
    expect(submitted.session_id).toBe(SESSION_ID);
    expect(submitted.lesson_version).toBe(LESSON_VERSION);
    expect(submitted.rubric_id).toBe(RUBRIC_ID);
    expect(submitted.rubric_version).toBe(RUBRIC_VERSION);
    expect(submitted.response).toBe(RESPONSE_TEXT);
    expect(submitted.assistance).toBe("unassisted");
    // The client names no ordinal, owner, run or replay key in the body.
    expect(submitted).not.toHaveProperty("attempt_number");
    expect(submitted).not.toHaveProperty("owner_id");
    expect(submitted).not.toHaveProperty("run_id");
    expect(submitted).not.toHaveProperty("idempotency_key");
    expect(bodyOf(assessment)).toEqual({ schema_version: 1 });

    // Assert: the states are announced and nothing was stored.
    await expectAnnouncement(/one judged attempt/i);
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });

  it("refuses a direct visit without a valid target and offers the way back", async () => {
    // Arrange
    const recorder = serve();
    renderAssessment(undefined);

    // Act
    await screen.findByRole("heading", { level: 1, name: "Assess your work" });

    // Assert: one honest state, no invented rubric and no control that would submit anything.
    expect(screen.getAllByRole("heading", { level: 1 })).toHaveLength(1);
    const empty = screen.getByRole("region", { name: "Open this assessment from the lesson" });
    expect(empty.textContent).toContain("no rubric");
    expect(empty.textContent).toContain("none of them can be supplied by an address");
    const back = within(empty).getByRole("link", { name: "Back to your journey" });
    expect(back.getAttribute("href")).toBe("/app/journey");
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(
      screen.queryByRole("region", { name: "The rubric your response is judged against" }),
    ).toBeNull();

    // Assert: no assessment route was read or written.
    expect(recorder.submissions).toHaveLength(0);
    expect(recorder.assessments).toHaveLength(0);
    expect(recorder.feedbackReads).toHaveLength(0);
  });

  it("keeps the response after a refusal and one replay key until the body changes", async () => {
    // Arrange: the first two submissions are refused, and the changed response is accepted.
    const recorder = serve({
      submit: (request) => {
        const body = bodyOf(request);
        return stringOf(body.response) === RESPONSE_TEXT
          ? jsonResponse(
              422,
              failureBody("INVALID_DOCUMENT", "The answer is longer than the documented ceiling."),
            )
          : submissionDocument(request, ATTEMPT_ID);
      },
    });
    renderAssessment(TARGET);
    await screen.findByRole("region", { name: "Your response" });

    // Act: submit once and let the server refuse.
    fillResponse(RESPONSE_TEXT);
    submitAttempt();
    const alert = await screen.findByRole("alert");

    // Assert: the published code is shown as text, the alert takes focus and the text is kept.
    expect(within(alert).getByText(/INVALID_DOCUMENT/)).toBeDefined();
    expect(alert.textContent).toContain("documented ceiling");
    await waitFor(() => {
      expect(document.activeElement).toBe(alert);
    });
    expect(valueOf(screen.getByRole("textbox", { name: "Your response" }))).toBe(RESPONSE_TEXT);
    await expectAnnouncement(/refused/i);

    // Act: retry the same body, which must reuse the same key.
    submitAttempt();
    await waitFor(() => {
      expect(recorder.submissions).toHaveLength(2);
    });
    const firstKey = recorder.submissions[0]?.headers.get("Idempotency-Key") ?? "";
    expect(recorder.submissions[1]?.headers.get("Idempotency-Key")).toBe(firstKey);

    // Act: change the body, which is a different request and mints a new key.
    const extended = `${RESPONSE_TEXT} The change is one line.`;
    fireEvent.change(screen.getByRole("textbox", { name: "Your response" }), { target: { value: extended } });
    submitAttempt();
    await screen.findByRole("region", { name: "The judgement of this attempt" });
    expect(recorder.submissions).toHaveLength(3);
    const changedKey = recorder.submissions[2]?.headers.get("Idempotency-Key") ?? "";
    expect(changedKey).not.toBe(firstKey);
    expect(UUID_PATTERN.test(changedKey)).toBe(true);
    expect(stringMember(bodyOf(recorder.submissions[2]), "response")).toBe(extended);
  });

  it("keeps the previous judgement while a new attempt is assessed and replaces it only on the answer", async () => {
    // Arrange: hold the second attempt's assessment until the test releases it.
    const gate = deferred();
    const recorder = serve({
      assess: async (request) => {
        if (attemptIdOf(request.url) === SECOND_ATTEMPT_ID) {
          await gate.promise;
        }
        return assessmentDocument(request);
      },
    });
    renderAssessment(TARGET);
    await screen.findByRole("region", { name: "Your response" });

    // Act: judge the first attempt.
    fillResponse(RESPONSE_TEXT);
    submitAttempt();
    const firstJudgement = await screen.findByRole("region", {
      name: "The judgement of this attempt",
    });
    expect(firstJudgement.textContent).toContain("Attempt one");

    // Act: submit the identical words as a second attempt, which is a new logical request.
    const form = screen.getByRole("region", { name: "Your response" });
    expect(form.textContent).toContain("that attempt was judged");
    submitAttempt();
    await waitFor(() => {
      expect(recorder.assessments).toHaveLength(2);
    });

    // Assert: the previous judgement stays readable while the assessment is in flight.
    const stillFirst = screen.getByRole("region", { name: "The judgement of this attempt" });
    expect(stillFirst.textContent).toContain("Attempt one");
    expect(screen.queryByText("Attempt two")).toBeNull();
    await expectAnnouncement(/Judging it against the frozen lesson and rubric/i);
    const firstSubmissionKey = recorder.submissions[0]?.headers.get("Idempotency-Key") ?? "";
    const secondSubmissionKey = recorder.submissions[1]?.headers.get("Idempotency-Key") ?? "";
    expect(secondSubmissionKey).not.toBe(firstSubmissionKey);
    expect(UUID_PATTERN.test(secondSubmissionKey)).toBe(true);

    // Act: release the held assessment.
    gate.release();
    await waitFor(() => {
      expect(
        screen.getByRole("region", { name: "The judgement of this attempt" }).textContent,
      ).toContain("Attempt two");
    });

    // Assert: the new judgement replaced the old one and the new material is named.
    expect(recorder.assessments[0]?.headers.get("Idempotency-Key")).not.toBe(
      recorder.assessments[1]?.headers.get("Idempotency-Key"),
    );
    const material = screen.getByRole("region", {
      name: "The material this attempt is frozen against",
    });
    expect(within(material).getByText("Attempt 2")).toBeDefined();
    expect(within(screen.getByRole("region", { name: "Your response" })).getByText("Attempt 2"))
      .toBeDefined();
    expect(window.localStorage.length).toBe(0);
  });

  it("keeps the judgement when the retry's assessment fails and retries it under the same key", async () => {
    // Arrange: the second attempt's assessment fails once and then succeeds.
    let secondAssessmentReads = 0;
    const recorder = serve({
      assess: (request) => {
        if (attemptIdOf(request.url) !== SECOND_ATTEMPT_ID) {
          return assessmentDocument(request);
        }
        secondAssessmentReads += 1;
        return secondAssessmentReads === 1
          ? jsonResponse(
              503,
              failureBody("SOURCE_UNAVAILABLE", "The model gateway could not answer in time.", {
                retryable: true,
              }),
            )
          : assessmentDocument(request);
      },
    });
    renderAssessment(TARGET);
    await screen.findByRole("region", { name: "Your response" });
    fillResponse(RESPONSE_TEXT);
    submitAttempt();
    await screen.findByRole("region", { name: "The judgement of this attempt" });

    // Act: the second attempt is saved but its assessment fails.
    submitAttempt();
    const alert = await screen.findByRole("alert");

    // Assert: the earlier judgement is still readable and the code is published.
    expect(screen.getByRole("region", { name: "The judgement of this attempt" }).textContent).toContain(
      "Attempt one",
    );
    expect(within(alert).getByText(/SOURCE_UNAVAILABLE/)).toBeDefined();
    expect(alert.textContent).toContain("Retry the assessment");

    // Act: retry the assessment, which must present the failed request's key again.
    fireEvent.click(within(alert).getByRole("button", { name: "Retry the assessment" }));
    await waitFor(() => {
      expect(
        screen.getByRole("region", { name: "The judgement of this attempt" }).textContent,
      ).toContain("Attempt two");
    });

    // Assert: both assessment requests for the second attempt carried the same key.
    expect(recorder.assessments).toHaveLength(3);
    expect(recorder.assessments[1]?.headers.get("Idempotency-Key")).toBe(
      recorder.assessments[2]?.headers.get("Idempotency-Key"),
    );
    // The attempt was not submitted again by the retry.
    expect(recorder.submissions).toHaveLength(2);
  });

  it("shows both frozen values and refuses to submit when the stored attempt disagrees", async () => {
    // Arrange: the server stores a lesson version the target did not name.
    const recorder = serve({
      submit: (request) => {
        const body = bodyOf(request);
        return jsonResponse(
          201,
          successBody({
            schema_version: 1,
            run_id: SUBMISSION_RUN_ID,
            attempt: attemptDocument(
              ATTEMPT_ID,
              stringMember(body, "response"),
              assistanceOf(body),
              { lesson_version: LESSON_VERSION + 1 },
            ),
            method: "written_explanation",
            assistance: "none",
            replayed: false,
          }),
        );
      },
    });
    renderAssessment(TARGET);
    await screen.findByRole("region", { name: "Your response" });
    fillResponse(RESPONSE_TEXT);

    // Act
    submitAttempt();

    // Assert: the disagreement is named with both values, in a table.
    const material = await screen.findByRole("region", {
      name: "The material this attempt is frozen against",
    });
    const table = within(material).getByRole("table", {
      name: "Frozen fact, target value and stored value",
    });
    expect(within(table).getAllByText(String(LESSON_VERSION))).toHaveLength(1);
    expect(within(table).getAllByText(String(LESSON_VERSION + 1))).toHaveLength(1);
    expect(within(table).getByText("Lesson version")).toBeDefined();
    expect(material.textContent).toContain("will not submit against the stale target");

    // Assert: the form is blocked and nothing was judged.
    expect(
      screen.getByRole("button", { name: "Submit this attempt" }).hasAttribute("disabled"),
    ).toBe(true);
    expect(recorder.assessments).toHaveLength(0);
    expect(recorder.feedbackReads).toHaveLength(0);
  });

  it("files a dispute at version 0, shows both versions on a stale refusal and reloads the list", async () => {
    // Arrange: the first filing is refused as stale and the reload lists the existing dispute.
    const recorder = serve({
      feedback: (request) => {
        const isReload = recorder.feedbackReads.indexOf(request) > 0;
        return feedbackDocument(request, null, isReload ? [DISPUTE_REVIEW] : []);
      },
      review: (request) => {
        const firstFiling = recorder.filings.length === 1;
        return firstFiling
          ? jsonResponse(
              409,
              failureBody("STALE_VERSION", "A review of this kind is already filed.", {
                details: { expected_version: 0, actual_version: 1 },
              }),
            )
          : filingDocument(request);
      },
    });
    renderAssessment(TARGET);
    await screen.findByRole("region", { name: "Your response" });
    fillResponse(RESPONSE_TEXT);
    submitAttempt();
    await screen.findByRole("region", { name: "The judgement of this attempt" });

    // Act: state a material dispute and file it.
    const rationale = "I dispute how the measurement criterion was read.";
    fireEvent.change(screen.getByLabelText("Your rationale"), { target: { value: rationale } });
    fireEvent.click(screen.getByLabelText(/This review is material/));
    fireEvent.click(screen.getByRole("button", { name: "File this review" }));
    const alert = await screen.findByRole("alert");

    // Assert: the filing asserted version 0 with the session token and its own key.
    const firstFiling = recorder.filings[0];
    const firstBody = bodyOf(firstFiling);
    expect(firstBody.kind).toBe("dispute");
    expect(firstBody.rationale).toBe(rationale);
    expect(firstBody.material).toBe(true);
    expect(firstBody.expected_version).toBe(0);
    expect(firstFiling?.headers.get("X-CSRF-Token")).toBe("csrf-synthetic-token");
    expect(UUID_PATTERN.test(firstFiling?.headers.get("Idempotency-Key") ?? "")).toBe(true);

    // Assert: both versions are shown and the judgement stays readable.
    expect(alert.textContent).toContain("review-note version 0");
    expect(alert.textContent).toContain("version 1");
    expect(screen.getByRole("region", { name: "The judgement of this attempt" }).textContent).toContain(
      "Attempt one",
    );

    // Act: reload the review list, which is the only way the version changes.
    fireEvent.click(within(alert).getByRole("button", { name: "Reload the review list" }));
    await waitFor(() => {
      expect(recorder.feedbackReads).toHaveLength(2);
    });
    const reviews = screen.getByRole("region", {
      name: "Reviews filed against this judgement",
    });
    expect(within(reviews).getByText("Dispute")).toBeDefined();
    expect(reviews.textContent).toContain(DISPUTE_REVIEW.rationale);
    const versionLine = screen.getByText(/The review-note version this filing asserts is/);
    expect(versionLine.textContent).toContain("is 1");
    expect(versionLine.textContent).toContain("one review of this kind is listed");

    // Act: file the review again, now at version 1, which the server accepts.
    fireEvent.change(screen.getByLabelText("Your rationale"), {
      target: { value: `${rationale} One line added.` },
    });
    fireEvent.click(screen.getByRole("button", { name: "File this review" }));
    await waitFor(() => {
      expect(recorder.filings).toHaveLength(2);
    });

    // Assert: the second filing asserted version 1 and a different key, and the review is listed.
    const secondBody = bodyOf(recorder.filings[1]);
    expect(secondBody.expected_version).toBe(1);
    expect(recorder.filings[1]?.headers.get("Idempotency-Key")).not.toBe(
      recorder.filings[0]?.headers.get("Idempotency-Key"),
    );
    const filed = await screen.findByText(/Your review was recorded/);
    expect(filed).toBeDefined();
    expect(reviews.textContent).toContain("One line added.");
    expect(screen.getByRole("region", { name: "The judgement of this attempt" }).textContent).toContain(
      "Attempt one",
    );
  });

  it("files a correction at version 0 while a dispute is listed and shows the superseding judgement", async () => {
    // Arrange: the listed dispute belongs to the other kind, so a correction still asserts 0.
    const superseding = evaluationDocument(ATTEMPT_ID, "A corrected judgement: **a measurement was supplied**.", {
      id: SUPERSEDING_EVALUATION_ID,
    });
    const recorder = serve({
      feedback: (request) => feedbackDocument(request, null, [DISPUTE_REVIEW]),
      review: (request) => filingDocument(request, { superseding }),
    });
    renderAssessment(TARGET);
    await screen.findByRole("region", { name: "Your response" });
    fillResponse(RESPONSE_TEXT);
    submitAttempt();
    await screen.findByRole("region", { name: "The judgement of this attempt" });

    // Act: choose a correction, state it and file it.
    fireEvent.click(screen.getByLabelText("Correct this judgement"));
    expect(
      screen.getByText(/The review-note version this filing asserts is/).textContent,
    ).toContain("is 0");
    fireEvent.change(screen.getByLabelText("Your rationale"), {
      target: { value: "A correction: the measurement is in the test output." },
    });
    fireEvent.click(screen.getByRole("button", { name: "File this review" }));
    await waitFor(() => {
      expect(recorder.filings).toHaveLength(1);
    });

    // Assert: the filing is a correction at version 0, with its own key.
    const body = bodyOf(recorder.filings[0]);
    expect(body.kind).toBe("correction");
    expect(body.expected_version).toBe(0);
    expect(body.material).toBe(false);
    expect(recorder.filings[0]?.headers.get("Idempotency-Key")).not.toBe(
      recorder.submissions[0]?.headers.get("Idempotency-Key"),
    );

    // Assert: the original judgement stays readable and the superseding judgement is shown.
    const judgement = screen.getByRole("region", { name: "The judgement of this attempt" });
    expect(judgement.textContent).toContain("Attempt one");
    expect(screen.getByRole("region", { name: "Reviews filed against this judgement" })
      .textContent).toContain("A correction: the measurement is in the test output.");
    const supersedingHeading = screen.getByRole("heading", {
      name: "The superseding judgement a correction produced",
    });
    expect(supersedingHeading).toBeDefined();
    expect(screen.getByText("a measurement was supplied")).toBeDefined();
    expect(screen.getByText(/Your review was recorded/)).toBeDefined();
  });

  it("shows the judgement when the review list cannot be read and enables filing after a reload", async () => {
    // Arrange: the first feedback read fails, the second succeeds.
    let feedbackReads = 0;
    serve({
      feedback: (request) => {
        feedbackReads += 1;
        return feedbackReads === 1
          ? jsonResponse(
              503,
              failureBody("SOURCE_UNAVAILABLE", "The feedback could not be read yet.", {
                retryable: true,
              }),
            )
          : feedbackDocument(request, null, []);
      },
    });
    renderAssessment(TARGET);
    await screen.findByRole("region", { name: "Your response" });
    fillResponse(RESPONSE_TEXT);
    submitAttempt();

    // Act: the judgement arrives and its review list does not.
    const judgement = await screen.findByRole("region", {
      name: "The judgement of this attempt",
    });
    const alert = await screen.findByRole("alert");

    // Assert: the judgement is rendered from the assessment result, not withheld for the read.
    expect(judgement.textContent).toContain("Attempt one");
    expect(within(alert).getByText(/SOURCE_UNAVAILABLE/)).toBeDefined();
    await waitFor(() => {
      expect(document.activeElement).toBe(alert);
    });
    const reviews = screen.getByRole("region", {
      name: "Reviews filed against this judgement",
    });
    expect(reviews.textContent).toContain("The review list could not be read");
    // Filing is unavailable because the page will not guess the asserted version.
    expect(screen.queryByRole("button", { name: "File this review" })).toBeNull();
    expect(screen.queryByLabelText("Dispute this judgement")).toBeNull();

    // Act: reload the list, which enables the form.
    fireEvent.click(within(reviews).getByRole("button", { name: "Reload the review list" }));

    // Assert
    const form = await screen.findByRole("button", { name: "File this review" });
    expect(form.getAttribute("disabled")).toBeNull();
    expect(screen.getByLabelText("Dispute this judgement")).toBeDefined();
    expect(screen.getByRole("region", { name: "The judgement of this attempt" }).textContent).toContain(
      "Attempt one",
    );
  });

  it("announces a replayed submission and names the attempt it replayed", async () => {
    // Arrange: the submission route reports that its key already committed the attempt.
    const recorder = serve({
      submit: (request) => {
        const body = bodyOf(request);
        return jsonResponse(
          201,
          successBody({
            schema_version: 1,
            run_id: SUBMISSION_RUN_ID,
            attempt: attemptDocument(
              ATTEMPT_ID,
              stringMember(body, "response"),
              assistanceOf(body),
            ),
            method: "written_explanation",
            assistance: "none",
            replayed: true,
          }),
        );
      },
    });
    renderAssessment(TARGET);
    await screen.findByRole("region", { name: "Your response" });
    fillResponse(RESPONSE_TEXT);

    // Act
    submitAttempt();
    const material = await screen.findByRole("region", {
      name: "The material this attempt is frozen against",
    });

    // Assert: the replay is stated in the material facts and announced by the live region.
    expect(material.textContent).toContain(
      "This submission replayed the attempt an earlier request committed under the same replay key.",
    );
    await expectAnnouncement(/replayed/i);
    await screen.findByRole("region", { name: "The judgement of this attempt" });
    expect(recorder.submissions).toHaveLength(1);
  });

  it("states the five-step sequence once and adds no control to it", async () => {
    // Arrange
    serve();
    renderAssessment(TARGET);

    // Act: the ready view opens above the frozen target it describes.
    await screen.findByRole("heading", { level: 1, name: "Assess your work" });
    const sequence = screen.getByRole("region", { name: "How this works" });

    // Assert: one ordered list states the five steps in the learner's words, in this order.
    expect(within(sequence).getAllByRole("listitem").map((step) => step.textContent)).toEqual([
      "Write your answer in your own words.",
      "Read the criteria the answer is judged against.",
      "Submit this attempt.",
      "Read the rubric feedback on the attempt.",
      "Choose whether to retry or to review what was filed.",
    ]);
    expect(screen.getAllByRole("region", { name: "How this works" })).toHaveLength(1);
    expect(screen.getAllByText("Write your answer in your own words.")).toHaveLength(1);
    const targetRegion = screen.getByRole("region", {
      name: "The frozen material this attempt is judged against",
    });
    expect(
      sequence.compareDocumentPosition(targetRegion) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    // Assert: the list names the order only, with no control, no score and no promise of a pass.
    expect(within(sequence).queryAllByRole("button")).toHaveLength(0);
    expect(within(sequence).queryAllByRole("link")).toHaveLength(0);
    expect(within(sequence).queryAllByRole("textbox")).toHaveLength(0);
    expect(within(sequence).queryAllByRole("combobox")).toHaveLength(0);
    expect(sequence.querySelectorAll("a, button, input, select, textarea")).toHaveLength(0);
    expect(sequence.textContent).not.toMatch(/pass|fail|score|grade|%/iu);
  });

  it("keeps the criteria reachable before the attempt form", async () => {
    // Arrange
    serve();
    renderAssessment(TARGET);

    // Act
    await screen.findByRole("heading", { level: 1, name: "Assess your work" });
    const rubric = screen.getByRole("region", {
      name: "The rubric your response is judged against",
    });
    const attempt = screen.getByRole("region", { name: "Your attempt" });
    const form = screen.getByRole("region", { name: "Your response" });

    // Assert: the whole rubric is in document order before the attempt region and its form.
    expect(
      rubric.compareDocumentPosition(attempt) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(
      rubric.compareDocumentPosition(form) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(within(rubric).getAllByRole("listitem")).toHaveLength(CRITERIA.length);
    // It stays inspectable rather than being moved behind a disclosure or a pointer-only panel.
    expect(rubric.closest("details")).toBeNull();
    expect(rubric.closest("[aria-expanded]")).toBeNull();
  });

  it("labels the attempt region and keeps the submit control's name", async () => {
    // Arrange
    serve();
    renderAssessment(TARGET);

    // Act
    await screen.findByRole("heading", { level: 1, name: "Assess your work" });
    const attempt = screen.getByRole("region", { name: "Your attempt" });

    // Assert: the region carries the sequence's own words as its heading.
    expect(within(attempt).getByRole("heading", { name: "Your attempt" })).toBeDefined();

    // Assert: the submit control keeps its existing name and is the only control that sends.
    const submit = within(attempt).getByRole("button", { name: "Submit this attempt" });
    expect(submit.hasAttribute("disabled")).toBe(false);
    expect(within(attempt).getAllByRole("button")).toHaveLength(1);

    // Assert: the form fields and the four published assistance levels behave as before.
    expect(within(attempt).getByRole("textbox", { name: "Your response" })).toBeDefined();
    const assistance = within(attempt).getByRole("combobox", {
      name: "Assistance you received",
    });
    expect(
      Array.from(assistance.querySelectorAll("option")).map((option) => option.textContent),
    ).toEqual([
      "Choose how much help you had",
      "No assistance: I worked this out independently",
      "Hints or partial guidance",
      "I was shown a direct solution",
      "Not recorded: I cannot say how much help I had",
    ]);
  });

  it("says the judgement is feedback on this attempt and that a retry keeps the earlier one inspectable", async () => {
    // Arrange
    serve();
    renderAssessment(TARGET);
    await screen.findByRole("region", { name: "Your attempt" });

    // Act: one attempt is written and judged.
    fillResponse(RESPONSE_TEXT);
    submitAttempt();
    const judgement = await screen.findByRole("region", {
      name: "The judgement of this attempt",
    });

    // Assert: one sentence ties the feedback to this attempt and says a retry files a new record.
    const sentence =
      "This feedback is on this attempt only: a retry submits a new attempt with its own identifier, " +
      "and this attempt and its judgement stay filed as separate records a retry never overwrites.";
    expect(judgement.textContent).toContain(sentence);
    expect(screen.getAllByText(/This feedback is on this attempt only/)).toHaveLength(1);

    // Assert: the retry is the existing submit control, and no second retry was added.
    const attempt = screen.getByRole("region", { name: "Your attempt" });
    expect(within(attempt).getAllByRole("button", { name: "Submit this attempt" })).toHaveLength(
      1,
    );
    expect(screen.queryByRole("button", { name: /retry/iu })).toBeNull();

    // Act: the retry is submitted, which is a new attempt rather than an edit of the first.
    submitAttempt();
    await waitFor(() => {
      expect(
        screen.getByRole("region", { name: "The judgement of this attempt" }).textContent,
      ).toContain("Attempt two");
    });

    // Assert: the guarantee is stated for the new attempt too, and still only once.
    expect(
      screen.getByRole("region", { name: "The judgement of this attempt" }).textContent,
    ).toContain(sentence);
    expect(screen.getAllByText(/This feedback is on this attempt only/)).toHaveLength(1);
    expect(
      within(screen.getByRole("region", { name: "Your attempt" })).getAllByRole("button", {
        name: "Submit this attempt",
      }),
    ).toHaveLength(1);
  });

  it("keeps the learner's answer after a failed submission and offers the existing retry", async () => {
    // Arrange: the submission route refuses the attempt with its documented code.
    const recorder = serve({
      submit: () =>
        jsonResponse(
          503,
          failureBody("SOURCE_UNAVAILABLE", "The attempt could not be stored yet.", {
            retryable: true,
          }),
        ),
    });
    renderAssessment(TARGET);
    await screen.findByRole("region", { name: "Your attempt" });

    // Act
    fillResponse(RESPONSE_TEXT);
    submitAttempt();
    const alert = await screen.findByRole("alert");

    // Assert: the alert keeps its own title, the published code and the recovery sentence.
    await waitFor(() => {
      expect(document.activeElement).toBe(alert);
    });
    expect(alert.textContent).toContain("Your attempt was not saved");
    expect(within(alert).getByText(/SOURCE_UNAVAILABLE/)).toBeDefined();
    expect(alert.textContent).toContain(
      "Trying again sends the same attempt under the same replay key",
    );

    // Assert: the answer and the assistance choice stay exactly as the learner left them.
    expect(valueOf(screen.getByRole("textbox", { name: "Your response" }))).toBe(RESPONSE_TEXT);
    expect(valueOf(screen.getByRole("combobox", { name: "Assistance you received" }))).toBe(
      "unassisted",
    );

    // Assert: every frozen reference stays on screen, unchanged by the failure.
    const frozen = screen.getByRole("region", {
      name: "The frozen material this attempt is judged against",
    });
    expect(within(frozen).getByText(PACK_ID)).toBeDefined();
    expect(frozen.textContent).toContain(RUBRIC_ID);
    expect(frozen.textContent).toContain(RUBRIC_VERSION);
    expect(within(frozen).getByText(String(LESSON_VERSION))).toBeDefined();
    expect(
      within(screen.getByRole("region", { name: "The rubric your response is judged against" }))
        .getAllByRole("listitem"),
    ).toHaveLength(CRITERIA.length);

    // Assert: the existing submit control is the offered retry, enabled and under its own name.
    const attempt = screen.getByRole("region", { name: "Your attempt" });
    const retry = within(attempt).getByRole("button", { name: "Submit this attempt" });
    expect(retry.hasAttribute("disabled")).toBe(false);
    expect(recorder.submissions).toHaveLength(1);
  });

  it("keeps every frozen reference and the rubric identifier verbatim", async () => {
    // Arrange
    serve();
    renderAssessment(TARGET);

    // Act
    await screen.findByRole("heading", { level: 1, name: "Assess your work" });
    const frozen = screen.getByRole("region", {
      name: "The frozen material this attempt is judged against",
    });

    // Assert: every reference the lesson passed is printed as the lesson passed it, in order.
    const facts = Array.from(frozen.querySelectorAll("dl > div")).map((row) => [
      row.querySelector("dt")?.textContent ?? "",
      row.querySelector("dd")?.textContent ?? "",
    ]);
    expect(facts).toEqual([
      ["Journey", JOURNEY_ID],
      ["Activity", ACTIVITY_ID],
      ["Source pack", `${PACK_ID} at version 2`],
      ["Lesson version", String(LESSON_VERSION)],
      ["Rubric", `${RUBRIC_ID} at version ${RUBRIC_VERSION}`],
    ]);
    // The identifiers are printed as data, so no rendering can reword or abbreviate them.
    expect(within(frozen).getByText(JOURNEY_ID).tagName).toBe("CODE");
    expect(within(frozen).getByText(RUBRIC_ID).tagName).toBe("CODE");
    expect(within(frozen).getByText(PACK_ID).tagName).toBe("CODE");

    // Assert: the rubric keeps its own record and revision, with every criterion's identifier.
    const rubric = screen.getByRole("region", {
      name: "The rubric your response is judged against",
    });
    expect(rubric.textContent).toContain(`rubric version ${RUBRIC_VERSION}`);
    for (const criterion of CRITERIA) {
      expect(rubric.textContent).toContain(criterion.id);
      expect(within(rubric).getByText(criterion.id).tagName).toBe("CODE");
    }
  });

  it("keeps the filed attempts and assistance history keyboard reachable", async () => {
    // Arrange: the feedback read lists the dispute already filed against the judgement.
    serve({ feedback: (request) => feedbackDocument(request, null, [DISPUTE_REVIEW]) });
    renderAssessment(TARGET);
    await screen.findByRole("region", { name: "Your attempt" });

    // Act: one attempt is judged, and its filed history is read back.
    fillResponse(RESPONSE_TEXT);
    submitAttempt();
    const judgement = await screen.findByRole("region", {
      name: "The judgement of this attempt",
    });
    await screen.findByText("Dispute");

    // Assert: the judgement names the filed record with this attempt's own identifier.
    const record = within(judgement).getByText("Filed record").closest("div");
    expect(record?.textContent).toContain(EVALUATION_ID);
    expect(record?.textContent).toContain(ATTEMPT_ID);
    expect(judgement.querySelectorAll("[tabindex='-1']")).toHaveLength(0);

    // Assert: the assistance history stays readable beside it and is not hidden from the keyboard.
    const frozen = screen.getByRole("region", {
      name: "The material this attempt is frozen against",
    });
    expect(within(frozen).getByText("Attempt 1")).toBeDefined();
    expect(frozen.textContent).toContain("None: the answer was recorded as unassisted");
    expect(frozen.querySelectorAll("[aria-hidden='true']")).toHaveLength(0);
    expect(frozen.closest("[aria-hidden='true']")).toBeNull();

    // Assert: every filed review is a list item with its own heading, in the accessibility tree.
    const reviews = screen.getByRole("region", {
      name: "Reviews filed against this judgement",
    });
    const filed = within(reviews).getByRole("listitem");
    expect(within(filed).getByRole("heading", { name: "Dispute" })).toBeDefined();
    expect(filed.textContent).toContain(DISPUTE_REVIEW.rationale);
    expect(reviews.querySelectorAll("[aria-hidden='true']")).toHaveLength(0);
    expect(reviews.closest("[aria-hidden='true']")).toBeNull();
    expect(reviews.querySelectorAll("[tabindex='-1']")).toHaveLength(0);

    // Assert: the filing controls that reach the history are enabled buttons, not pointer-only.
    expect(screen.getByRole("button", { name: "File this review" }).hasAttribute("disabled")).toBe(
      false,
    );
  });
});
