import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { components, operations } from "../../api/generated";
import type { InputMetadata } from "../../api/i1Inputs";
import {
  failureBody,
  jsonResponse,
  JOURNEY_ID,
  journeySummary,
  metaResponse,
  SESSION_VIEW,
  sessionResponse,
  stubFetch,
  successBody,
} from "../../test/apiStubs";
import type { ApiStub, StubbedRequest } from "../../test/apiStubs";
import { renderRoute } from "../../test/renderRoute";

/**
 * Page tests for the review step, mounted on the real route table.
 *
 * Every value is synthetic: the identifiers are invented, the requirement sentence and the claim
 * text describe an invented practice project, and the hashes are repeated digits rather than
 * digests of anything. The stubs answer the analysis routes in the envelope shapes the contract
 * publishes and keep the state a real server would keep, so an assertion is about the page's
 * behaviour rather than a hand-built document.
 *
 * The claims these tests make are the card's acceptance criteria: a journey identifier from the
 * account's own list (never the address), three starts in dependency order with the session token
 * and one replay key per request, a bounded status poll that stops at the published states, the
 * authoritative requirements and gap reads behind the two panels, a retry that keeps the chosen
 * inputs and replays a recorded key, and a failure that is announced and focused.
 */

/** Path of the one journey the session sees, as the client builds it. */
const JOURNEY_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}`;

/** Path of that journey's analysis collection. */
const ANALYSES_PATH = `${JOURNEY_PATH}/analyses`;

/** Saved job advert the page analyses. */
const JOB_INPUT_ID = "source:0190f3a0-1000-7000-8000-abcdefabcdef";

/** Saved experience text the page analyses. */
const CANDIDATE_INPUT_ID = "source:0190f3a0-2000-7000-8000-abcdefabcdef";

/** Run identifier the job start receipt names. */
const JOB_RUN_ID = "run:0190f3a0-3000-7000-8000-abcdefabcdef";

/** Run identifier the candidate start receipt names. */
const CANDIDATE_RUN_ID = "run:0190f3a0-4000-7000-8000-abcdefabcdef";

/** Run identifier the gap start receipt names. */
const GAPS_RUN_ID = "run:0190f3a0-5000-7000-8000-abcdefabcdef";

/** Requirement record the gap finding pins. */
const REQUIREMENT_ID = "requirement:0190f3a0-6000-7000-8000-abcdefabcdef";

/** Scoped claim the gap finding cites. */
const CLAIM_ID = "claim:0190f3a0-7000-7000-8000-abcdefabcdef";

/** Canonical skill the synthetic requirement maps to. */
const SKILL_ID = "skill:csharp";

/** A second canonical skill, covered by the learner's own claim rather than a stored source. */
const SELF_SKILL_ID = "skill:distributed-systems";

/** Gap record the documented finding published. */
const DOCUMENTED_GAP_ID = "gap:0190f3a0-8000-7000-8000-abcdefabcdef";

/** Gap record the self-reported finding published. */
const SELF_GAP_ID = "gap:0190f3a0-9000-7000-8000-abcdefabcdef";

/** Scoped self-reported claim the correction may cite. */
const SELF_CLAIM_ID = "claim:0190f3a0-a000-7000-8000-abcdefabcdef";

/** Profile a previous review of the documented finding already created. */
const REVIEWED_PROFILE_ID = "profile:0190f3a0-b000-7000-8000-abcdefabcdef";

/** UUID shape a replay key must have; the server accepts any URL-safe identifier of that length. */
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/**
 * The contract's `profile:<uuid7>` grammar, exactly as the backend publishes it.
 *
 * The version nibble `7` and the `0b10` variant digits are part of the pattern, so a version 4
 * identifier, which `crypto.randomUUID()` returns, does not match it.
 */
const PROFILE_ID_PATTERN =
  /^profile:[0-9a-f]{8}-[0-9a-f]{4}-7[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/;

/** One persisted run status, as the status route publishes it. */
type RunStatus =
  operations["readJourneyAnalysisStatus"]["responses"][200]["content"]["application/json"]["result"];

/** One parsed request body, typed as the object the assertions read. */
type JsonBody = Record<string, unknown>;

/**
 * Builds the path of one run's persisted status.
 * @param runId Run identifier the start receipt named.
 * @returns The concrete path a status read is sent to.
 */
function statusPathOf(runId: string): string {
  return `${ANALYSES_PATH}/${encodeURIComponent(runId)}/status`;
}

/**
 * Builds the path of one run's committed requirements.
 * @param runId Run identifier the start receipt named.
 * @returns The concrete path a requirements read is sent to.
 */
function requirementsPathOf(runId: string): string {
  return `${ANALYSES_PATH}/${encodeURIComponent(runId)}/requirements`;
}

/**
 * Builds the path of one run's committed gap analysis.
 * @param runId Run identifier the start receipt named.
 * @returns The concrete path a gaps read is sent to.
 */
function gapsPathOf(runId: string): string {
  return `${ANALYSES_PATH}/${encodeURIComponent(runId)}/gaps`;
}

/** Path of the journey's review decision route. */
const REVIEW_PATH = `${JOURNEY_PATH}/gap-review`;

/**
 * Builds the path of one gap record's saved review.
 * @param gapId `gap:<uuid7>` identifier the gaps read published.
 * @returns The concrete path a saved-review read is sent to.
 */
function reviewPathOf(gapId: string): string {
  return `${REVIEW_PATH}/${encodeURIComponent(gapId)}`;
}

/**
 * Builds one saved input metadata entry as the list route publishes it.
 * @param overrides Members to replace in the default entry.
 * @returns The metadata entry.
 */
function inputMetadata(overrides: Partial<InputMetadata> = {}): InputMetadata {
  return {
    schema_version: 1,
    input_id: JOB_INPUT_ID,
    kind: "job_text",
    title: "Pasted job advert",
    applicability: "the job this journey targets",
    content_hash: "1".repeat(64),
    byte_count: 96,
    created_at: "2026-12-05T09:00:00Z",
    version: 1,
    visibility: "journey_private",
    publisher: null,
    ...overrides,
  };
}

/**
 * Builds the saved job advert entry.
 * @returns The job input metadata.
 */
function jobInput(): InputMetadata {
  return inputMetadata();
}

/**
 * Builds the saved experience entry.
 * @returns The candidate input metadata.
 */
function candidateInput(): InputMetadata {
  return inputMetadata({
    input_id: CANDIDATE_INPUT_ID,
    kind: "candidate_text",
    title: "Pasted experience",
    content_hash: "2".repeat(64),
    byte_count: 84,
  });
}

/**
 * Builds one persisted status document with the members the page reads.
 * @param runId Run the document describes.
 * @param operation Registered operation name the run belongs to.
 * @param overrides Members to replace, for example a `needs_input` state.
 * @returns The typed status document.
 */
function statusDocument(
  runId: string,
  operation: string,
  overrides: Partial<RunStatus> = {},
): RunStatus {
  return {
    schema_version: 1,
    run_id: runId,
    operation,
    status: "complete",
    inputs: [],
    checkpoints: 3,
    stage: "result_ready",
    resumable: false,
    result_available: true,
    started_at: "2026-12-05T10:00:00Z",
    finished_at: "2026-12-05T10:00:01Z",
    ...overrides,
  };
}

/**
 * Wraps one status document in the status route's success envelope.
 * @param runId Run the document describes.
 * @param operation Registered operation name the run belongs to.
 * @param overrides Members to replace in the document.
 * @returns A response the page's status read can parse.
 */
function statusResponse(
  runId: string,
  operation: string,
  overrides: Partial<RunStatus> = {},
): Response {
  return jsonResponse(200, successBody(statusDocument(runId, operation, overrides)));
}

/**
 * Builds the start success document the route publishes, which is not a nested envelope.
 * @param kind Analysis kind the start requested.
 * @param runId Run identifier the receipt names.
 * @param body Parsed start body the request carried.
 * @returns The start envelope body.
 */
function startDocument(kind: string, runId: string, body: JsonBody): unknown {
  const receipt =
    kind === "gaps"
      ? {
          schema_version: 1,
          replayed: false,
          job_run_id: typeof body.job_run_id === "string" ? body.job_run_id : null,
          candidate_run_id:
            typeof body.candidate_run_id === "string" ? body.candidate_run_id : null,
        }
      : {
          schema_version: 1,
          replayed: false,
          source_id: typeof body.source_id === "string" ? body.source_id : null,
          source_version: 1,
        };
  return {
    schema_version: 1,
    status: "complete",
    operation: `analyse_${kind}`,
    run_id: runId,
    result: receipt,
  };
}

/**
 * Reads one parsed request body as an object.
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
 * Reads the analysis kind one recorded start carried.
 * @param request Recorded start request.
 * @returns The kind the body selects.
 */
function kindOf(request: StubbedRequest | undefined): string {
  const kind = bodyOf(request).kind;
  if (typeof kind !== "string") {
    throw new Error("the start body carried no analysis kind");
  }
  return kind;
}

/**
 * Reads the current value of a text control without asserting its concrete type.
 * @param element Control the test looked up by its label.
 * @returns The control's value, or the empty string for an element without one.
 */
function valueOf(element: HTMLElement): string {
  if (element instanceof HTMLTextAreaElement || element instanceof HTMLInputElement) {
    return element.value;
  }
  return "";
}

/**
 * Reads one string member of a recorded request body.
 * @param request Recorded request.
 * @param key Member name.
 * @returns The submitted string.
 */
function stringMember(request: StubbedRequest | undefined, key: string): string {
  const value = bodyOf(request)[key];
  if (typeof value !== "string") {
    throw new Error(`the request body member ${key} was not a string`);
  }
  return value;
}

/**
 * Builds the committed requirements document the detail route publishes.
 * @returns The job analysis result with one explicit requirement and a withheld second passage.
 */
function requirementsDocument(): components["schemas"]["AnalyseJobResult"] {
  return {
    schema_version: 1,
    analysis_run_id: JOB_RUN_ID,
    source_id: JOB_INPUT_ID,
    source_version: 1,
    content_hash: "3".repeat(64),
    policy_version: "analysis-policy-v2",
    prompt_version: "analyse-job/v2",
    model: "scripted-fixture",
    output_schema_name: "analyse-job",
    output_schema_version: 2,
    repairs: 0,
    usage: { schema_version: 1, unknown: true },
    unknowns: ["The posting does not state the expected depth."],
    replayed: false,
    duration_ms: 12,
    requirements: [
      {
        schema_version: 1,
        logical_key: "requirement-logical-1",
        text: "Synthetic requirement: build deterministic fixtures.",
        priority: "essential",
        basis: "explicit",
        basis_note: null,
        uncertainty: "The posting does not state the expected depth.",
        spans: [
          {
            schema_version: 1,
            snapshot_id: JOB_INPUT_ID,
            start: 0,
            end: 12,
            excerpt: "Synthetic req",
          },
        ],
      },
      {
        schema_version: 1,
        logical_key: "requirement-logical-2",
        text: "Synthetic inferred topic: review test data.",
        priority: "uncertain",
        basis: "inferred",
        basis_note: "Inferred from the synthetic posting's testing topic.",
        uncertainty: null,
        spans: [],
      },
    ],
  };
}

/**
 * Builds the committed gap document the gaps route publishes.
 *
 * The documented finding rests on a source-backed claim; the self-reported finding rests on the
 * learner's own claim about another skill, which is the one basis whose claim references a
 * correction may cite.
 * @returns The gap result with one documented and one self-reported mapping.
 */
function gapDocument(): components["schemas"]["AnalyseGapsResult"] {
  return {
    schema_version: 1,
    analysis_run_id: GAPS_RUN_ID,
    policy_version: "gap-policy-v2",
    findings: [
      {
        schema_version: 1,
        gap_id: DOCUMENTED_GAP_ID,
        gap_version: 1,
        requirement: { schema_version: 1, id: REQUIREMENT_ID, version: 2 },
        skill_id: SKILL_ID,
        priority: "essential",
        depth: "working depth",
        classification: "supported",
        basis: "documented",
        rationale: "The synthetic experience states one fixture pipeline in this skill.",
        uncertainty: "The posting does not state the expected depth.",
        transfer_scope: null,
        mapping: {
          schema_version: 1,
          relation_type: "MAPS_TO_SKILL",
          from_id: REQUIREMENT_ID,
          to_id: SKILL_ID,
        },
        claim_refs: [{ schema_version: 1, id: CLAIM_ID, version: 2, skill_id: SKILL_ID }],
        source_refs: [{ schema_version: 1, id: CANDIDATE_INPUT_ID, version: 1 }],
        evidence_refs: [],
        spans: [
          {
            schema_version: 1,
            snapshot_id: CANDIDATE_INPUT_ID,
            start: 5,
            end: 20,
            excerpt: "synthetic span text",
          },
        ],
        recommendation: {
          schema_version: 1,
          kind: "objective",
          text: "Practise one fixture pipeline.",
        },
      },
      {
        schema_version: 1,
        gap_id: SELF_GAP_ID,
        gap_version: 1,
        requirement: { schema_version: 1, id: REQUIREMENT_ID, version: 2 },
        skill_id: SELF_SKILL_ID,
        priority: "desirable",
        depth: null,
        classification: "confirmed_learning_gap",
        basis: "self_reported",
        rationale: "Only the learner's own synthetic claim mentions this skill.",
        uncertainty: "No stored source states this, so the claim is not documentation.",
        transfer_scope: null,
        mapping: {
          schema_version: 1,
          relation_type: "MAPS_TO_SKILL",
          from_id: REQUIREMENT_ID,
          to_id: SELF_SKILL_ID,
        },
        claim_refs: [
          { schema_version: 1, id: SELF_CLAIM_ID, version: 2, skill_id: SELF_SKILL_ID },
        ],
        source_refs: [],
        evidence_refs: [],
        spans: [
          {
            schema_version: 1,
            snapshot_id: CANDIDATE_INPUT_ID,
            start: 21,
            end: 40,
            excerpt: "synthetic self-reported span",
          },
        ],
        recommendation: {
          schema_version: 1,
          kind: "diagnostic",
          text: "Ask one synthetic question about this skill.",
        },
      },
    ],
  };
}

/**
 * Builds one saved-review document, which is what a resume and a post-commit re-read see.
 *
 * Only the members this page and the correction form read are built: the record version, whether
 * it is current, the reviewed profile reference and the identifier. The stored analysis document is
 * the generated contract's business and nothing on this page re-derives it.
 * @param gapId The `gap:<uuid7>` record the review belongs to.
 * @param version Record version the read reported.
 * @param profile Reviewed profile reference, or null when no review created one yet.
 * @returns The success payload of a saved-review read.
 */
function storedReview(
  gapId: string,
  version: number,
  profile: { readonly profile_id: string; readonly profile_version: number } | null,
): unknown {
  return {
    schema_version: 1,
    gap_id: gapId,
    version,
    is_current: true,
    profile:
      profile === null
        ? null
        : {
            schema_version: 1,
            profile_id: profile.profile_id,
            profile_version: profile.profile_version,
          },
    analysis: { schema_version: 2, id: gapId, review_status: "pending_review" },
  };
}

/**
 * Answers one decision the happy path: the committed version after the version it asserted.
 * @param request Recorded decision request.
 * @returns The committed review result the form reads.
 */
function defaultReviewWrite(request: StubbedRequest): Response {
  const body = bodyOf(request);
  const expected = body.expected_version;
  return jsonResponse(
    200,
    successBody({
      schema_version: 1,
      intent: body.intent,
      replayed: false,
      analysis_version: typeof expected === "number" ? expected + 1 : 2,
      profile_version: 1,
    }),
  );
}

/** Answers one test may replace; every member falls back to the happy-path answer. */
type Answers = {
  readonly start?: (request: StubbedRequest) => Response | Promise<Response>;
  readonly jobStatus?: () => Response;
  readonly candidateStatus?: () => Response;
  readonly gapsStatus?: () => Response;
  readonly requirements?: () => Response;
  readonly gaps?: () => Response;
  readonly inputs?: () => Response;
  readonly journeys?: () => Response;
  readonly reviewRead?: (request: StubbedRequest) => Response | Promise<Response>;
  readonly reviewWrite?: (request: StubbedRequest) => Response | Promise<Response>;
};

/** The requests one test observed, in the order the page sent them. */
type Recorder = {
  readonly starts: StubbedRequest[];
  readonly statuses: StubbedRequest[];
  readonly requirements: StubbedRequest[];
  readonly gaps: StubbedRequest[];
  readonly reviewReads: StubbedRequest[];
  readonly reviewWrites: StubbedRequest[];
};

/**
 * Answers one analysis start from the body, naming the run that body's kind produces.
 * @param request Recorded start request.
 * @returns The start envelope with the run identifier for that kind.
 */
function defaultStart(request: StubbedRequest): Response {
  const body = bodyOf(request);
  const kind = kindOf(request);
  const runId =
    kind === "job" ? JOB_RUN_ID : kind === "candidate" ? CANDIDATE_RUN_ID : GAPS_RUN_ID;
  return jsonResponse(201, startDocument(kind, runId, body));
}

/**
 * Installs one in-memory analysis server as the page's fetch implementation.
 *
 * An unmatched request rejects like a dropped connection, so a page that asks for a route the test
 * did not describe shows its failure state instead of silently receiving an answer meant for
 * another route.
 * @param answers Responses to use instead of the happy-path ones.
 * @returns The requests the page sent, for the test's assertions.
 */
function serve(answers: Answers = {}): Recorder {
  const recorder: Recorder = {
    starts: [],
    statuses: [],
    requirements: [],
    gaps: [],
    reviewReads: [],
    reviewWrites: [],
  };
  const stubs: ApiStub[] = [
    // The shell's own handshake: build metadata and the session the guard reads.
    { path: "/api/v1/meta", respond: metaResponse },
    { path: "/api/v1/auth/session", respond: () => sessionResponse() },
    // The journey list is what the page proves its journey identifier from.
    {
      path: "/api/v1/journeys",
      respond:
        answers.journeys ??
        (() =>
          jsonResponse(200, successBody({ schema_version: 1, journeys: [journeySummary()] }))),
    },
    // The saved inputs the analysis start bodies name.
    {
      path: `${JOURNEY_PATH}/inputs`,
      respond:
        answers.inputs ??
        (() =>
          jsonResponse(
            200,
            successBody({ schema_version: 1, inputs: [jobInput(), candidateInput()] }),
          )),
    },
    {
      path: ANALYSES_PATH,
      method: "POST",
      respond: (request) => {
        recorder.starts.push(request);
        return (answers.start ?? defaultStart)(request);
      },
    },
    {
      path: statusPathOf(JOB_RUN_ID),
      respond: (request) => {
        recorder.statuses.push(request);
        return (answers.jobStatus ?? (() => statusResponse(JOB_RUN_ID, "analyse_job")))();
      },
    },
    {
      path: statusPathOf(CANDIDATE_RUN_ID),
      respond: (request) => {
        recorder.statuses.push(request);
        return (
          answers.candidateStatus ?? (() => statusResponse(CANDIDATE_RUN_ID, "analyse_candidate"))
        )();
      },
    },
    {
      path: statusPathOf(GAPS_RUN_ID),
      respond: (request) => {
        recorder.statuses.push(request);
        return (answers.gapsStatus ?? (() => statusResponse(GAPS_RUN_ID, "analyse_gaps")))();
      },
    },
    {
      path: requirementsPathOf(JOB_RUN_ID),
      respond: (request) => {
        recorder.requirements.push(request);
        return (
          answers.requirements ?? (() => jsonResponse(200, successBody(requirementsDocument())))
        )();
      },
    },
    {
      path: gapsPathOf(GAPS_RUN_ID),
      respond: (request) => {
        recorder.gaps.push(request);
        return (answers.gaps ?? (() => jsonResponse(200, successBody(gapDocument()))))();
      },
    },
    // The saved review each gap record reads; the decision write is installed beside this table
    // because the shared stub vocabulary has no PUT entry.
    ...[DOCUMENTED_GAP_ID, SELF_GAP_ID].map((gapId) => ({
      path: reviewPathOf(gapId),
      respond: (request: StubbedRequest) => {
        recorder.reviewReads.push(request);
        return answers.reviewRead
          ? answers.reviewRead(request)
          : jsonResponse(200, successBody(storedReview(gapId, 1, null)));
      },
    })),
  ];
  // The shared stub table answers GET routes. A decision is a PUT, which that vocabulary cannot
  // describe, so this wrapper records and answers the one write route and delegates the rest.
  const reads = stubFetch(stubs);
  vi.stubGlobal(
    "fetch",
    (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
      const url = String(input);
      const method = (init?.method ?? "GET").toUpperCase();
      if (method === "PUT" && url === REVIEW_PATH) {
        const rawBody = init?.body;
        const request: StubbedRequest = {
          url,
          method,
          body: typeof rawBody === "string" ? JSON.parse(rawBody) : undefined,
          headers: new Headers(init?.headers),
        };
        recorder.reviewWrites.push(request);
        return Promise.resolve((answers.reviewWrite ?? defaultReviewWrite)(request));
      }
      return reads(input, init);
    },
  );
  return recorder;
}

/**
 * Waits for the page's own progress region to announce a sentence.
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

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("AnalysisReviewPage", () => {
  it("starts the three analyses over the server's journey and renders their authoritative results", async () => {
    // Arrange: one saved job advert, one saved experience text, and a complete run for each kind.
    const recorder = serve();
    const router = renderRoute("/app/journey/review?journey_id=journey%3Aforeign");

    // Act: start the chain from the protected page.
    await screen.findByRole("heading", { level: 1, name: "Review the analysis" });
    await screen.findByRole("button", { name: "Start the analyses" });
    const progress = screen.getByRole("region", { name: "Analysis progress" });
    expect(within(progress).getByRole("status").textContent).toContain(
      "No analysis has been started.",
    );
    fireEvent.click(screen.getByRole("button", { name: "Start the analyses" }));

    // Assert: both result panels render the documents the routes returned.
    const requirements = await screen.findByRole("region", { name: "Requirements" });
    const mappings = await screen.findByRole("region", { name: "Candidate mappings" });

    // Assert: the three starts ran in dependency order, each with the session token and a key.
    expect(recorder.starts.map(kindOf)).toEqual(["job", "candidate", "gaps"]);
    for (const start of recorder.starts) {
      expect(start.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
      const key = start.headers.get("Idempotency-Key");
      expect(key).not.toBeNull();
      expect(UUID_PATTERN.test(key ?? "")).toBe(true);
    }
    expect(recorder.starts.map((start) => start.url)).toEqual([
      ANALYSES_PATH,
      ANALYSES_PATH,
      ANALYSES_PATH,
    ]);
    expect(stringMember(recorder.starts[0], "source_id")).toBe(JOB_INPUT_ID);
    expect(stringMember(recorder.starts[1], "source_id")).toBe(CANDIDATE_INPUT_ID);
    // The gap start carries the two run identifiers the earlier receipts named, never a guess.
    expect(stringMember(recorder.starts[2], "job_run_id")).toBe(JOB_RUN_ID);
    expect(stringMember(recorder.starts[2], "candidate_run_id")).toBe(CANDIDATE_RUN_ID);
    // The three requests are distinct attempts, so each owns its own replay key.
    expect(new Set(recorder.starts.map((start) => start.headers.get("Idempotency-Key"))).size).toBe(
      3,
    );

    // Assert: the two detail reads addressed the runs the start receipts named.
    expect(recorder.statuses.map((read) => read.url)).toEqual([
      statusPathOf(JOB_RUN_ID),
      statusPathOf(CANDIDATE_RUN_ID),
      statusPathOf(GAPS_RUN_ID),
    ]);
    expect(recorder.requirements.map((read) => read.url)).toEqual([requirementsPathOf(JOB_RUN_ID)]);
    expect(recorder.gaps.map((read) => read.url)).toEqual([gapsPathOf(GAPS_RUN_ID)]);

    // Assert: the requirement is rendered with the analysis's own labels and exact span.
    expect(
      within(requirements).getByRole("heading", { name: /build deterministic fixtures/ }),
    ).toBeDefined();
    expect(within(requirements).getByText("Must-have")).toBeDefined();
    expect(within(requirements).getByText("Quoted from the posting")).toBeDefined();
    expect(within(requirements).getByText(/Inferred, not a direct quote/)).toBeDefined();
    fireEvent.click(
      within(requirements).getByRole("button", { name: /Show source passage 1 of 1/ }),
    );
    expect(within(requirements).getByText(/offsets 0 to 12, end excluded/)).toBeDefined();
    expect(within(requirements).getByText("Synthetic req")).toBeDefined();

    // Assert: the mapping is rendered with its basis, classification and recommendation.
    expect(within(mappings).getByRole("heading", { name: SKILL_ID })).toBeDefined();
    expect(within(mappings).getByText("Documented experience")).toBeDefined();
    expect(within(mappings).getByText("Supported by the recorded experience")).toBeDefined();
    expect(
      within(mappings).getByText(/Recommended learning objective: Practise one fixture pipeline\./),
    ).toBeDefined();
    expect(within(mappings).getAllByText(REQUIREMENT_ID).length).toBeGreaterThan(0);
    expect(within(mappings).getAllByText(/at version 2/).length).toBeGreaterThan(0);

    // Assert: the progress region announced the finished chain and no draft reached storage.
    await expectAnnouncement(/All three analyses finished/);
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
    // The page read the journey from its own list and left the address exactly as it found it.
    expect(router.state.location.pathname).toBe("/app/journey/review");
    expect(router.state.location.search).toBe("?journey_id=journey%3Aforeign");
  });

  it("stops at a needs-input status, shows its stage and resumability, and replays the key on retry", async () => {
    // Arrange: the first job status stopped at its pins; the retry's read reports completion.
    let jobReads = 0;
    const recorder = serve({
      jobStatus: () => {
        jobReads += 1;
        return jobReads === 1
          ? statusResponse(JOB_RUN_ID, "analyse_job", {
              status: "needs_input",
              stage: "inputs_pinned",
              resumable: true,
              result_available: false,
              checkpoints: 1,
              finished_at: null,
            })
          : statusResponse(JOB_RUN_ID, "analyse_job");
      },
    });
    renderRoute("/app/journey/review");

    // Act: start once and let the page stop at the persisted needs-input state.
    fireEvent.click(await screen.findByRole("button", { name: "Start the analyses" }));
    await screen.findByText("The job advert analysis needs input");

    // Assert: the stage and resumability are stated, nothing downstream started, no result read.
    expect(screen.getAllByText("Inputs pinned").length).toBeGreaterThan(0);
    expect(screen.getAllByText("Yes: the pinned inputs can be resumed").length).toBeGreaterThan(0);
    expect(recorder.starts).toHaveLength(1);
    expect(recorder.statuses).toHaveLength(1);
    expect(recorder.requirements).toHaveLength(0);
    expect(recorder.gaps).toHaveLength(0);

    // Act: retry, which must reuse the recorded key and the chosen inputs.
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByRole("heading", { name: "Candidate mappings" });

    // Assert: the retried job start replays the same request, and the chain completes.
    expect(recorder.starts.map(kindOf)).toEqual(["job", "job", "candidate", "gaps"]);
    expect(recorder.starts[1]?.headers.get("Idempotency-Key")).toBe(
      recorder.starts[0]?.headers.get("Idempotency-Key"),
    );
    expect(stringMember(recorder.starts[1], "source_id")).toBe(JOB_INPUT_ID);
    expect(stringMember(recorder.starts[3], "job_run_id")).toBe(JOB_RUN_ID);
    expect(stringMember(recorder.starts[3], "candidate_run_id")).toBe(CANDIDATE_RUN_ID);
  });

  it("announces a failed run with its typed code, focuses the alert and retries the same attempt", async () => {
    // Arrange: the job run ends without a result, keeping its resumable pins.
    const recorder = serve({
      jobStatus: () =>
        statusResponse(JOB_RUN_ID, "analyse_job", {
          status: "failed",
          stage: "inputs_pinned",
          resumable: true,
          result_available: false,
          checkpoints: 1,
          error_code: "INVALID_MODEL_OUTPUT",
        }),
    });
    renderRoute("/app/journey/review");

    // Act
    fireEvent.click(await screen.findByRole("button", { name: "Start the analyses" }));
    const alert = await screen.findByRole("alert");

    // Assert: the code is shown as text, the alert holds focus and a retry is offered.
    expect(within(alert).getByText(/INVALID_MODEL_OUTPUT/)).toBeDefined();
    expect(within(alert).getByText(/finished with a partial result|failed/)).toBeDefined();
    await waitFor(() => {
      expect(document.activeElement).toBe(alert);
    });

    fireEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    await waitFor(() => {
      expect(recorder.starts).toHaveLength(2);
    });
    expect(recorder.starts[1]?.headers.get("Idempotency-Key")).toBe(
      recorder.starts[0]?.headers.get("Idempotency-Key"),
    );
  });

  it("issues one start when the start control is activated twice before the answer arrives", async () => {
    // Arrange: hold every start answer until the test releases it.
    const gate = deferred();
    const recorder = serve({
      start: async (request) => {
        await gate.promise;
        return defaultStart(request);
      },
    });
    renderRoute("/app/journey/review");

    // Act: two activations while the first request is still in flight.
    fireEvent.click(await screen.findByRole("button", { name: "Start the analyses" }));
    fireEvent.click(screen.getByRole("button", { name: "Analysing" }));
    await waitFor(() => {
      expect(recorder.starts).toHaveLength(1);
    });
    gate.release();

    // Assert: the chain completed with exactly one start per stage and no duplicate job start.
    await screen.findByRole("region", { name: "Candidate mappings" });
    expect(recorder.starts.filter((start) => kindOf(start) === "job")).toHaveLength(1);
    expect(recorder.starts).toHaveLength(3);
  });

  it("stops bounded status polling at the ceiling and offers a retry", async () => {
    // Arrange: every status read fails with a retryable refusal.
    const recorder = serve({
      jobStatus: () =>
        jsonResponse(
          503,
          failureBody("SOURCE_UNAVAILABLE", "The status could not be read yet.", {
            retryable: true,
          }),
        ),
    });
    renderRoute("/app/journey/review");

    // Act
    fireEvent.click(await screen.findByRole("button", { name: "Start the analyses" }));
    const alert = await screen.findByRole("alert", undefined, { timeout: 4000 });

    // Assert: the page asked at most the fixed number of times and says what it knows.
    expect(recorder.statuses).toHaveLength(5);
    expect(within(alert).getByText(/SOURCE_UNAVAILABLE/)).toBeDefined();
    expect(within(alert).getByRole("button", { name: "Try again" })).toBeDefined();
  });

  it("re-reads the authoritative gap result when the panel's retry is chosen", async () => {
    // Arrange: the first gap read fails, the second returns the committed document.
    let gapReads = 0;
    const recorder = serve({
      gaps: () => {
        gapReads += 1;
        return gapReads === 1
          ? jsonResponse(
              503,
              failureBody("SOURCE_UNAVAILABLE", "The committed result could not be read.", {
                retryable: true,
              }),
            )
          : jsonResponse(200, successBody(gapDocument()));
      },
    });
    renderRoute("/app/journey/review");

    // Act
    fireEvent.click(await screen.findByRole("button", { name: "Start the analyses" }));
    const mappings = await screen.findByRole("region", { name: "Candidate mappings" });
    expect(await within(mappings).findByText(/SOURCE_UNAVAILABLE/)).toBeDefined();
    fireEvent.click(within(mappings).getByRole("button", { name: "Try again" }));

    // Assert: the second read is the same run's authoritative document.
    expect(await within(mappings).findByRole("heading", { name: SKILL_ID })).toBeDefined();
    expect(recorder.gaps.map((read) => read.url)).toEqual([
      gapsPathOf(GAPS_RUN_ID),
      gapsPathOf(GAPS_RUN_ID),
    ]);
  });

  it("names each mapping's review control with its visible text and opens the decision form", async () => {
    // Arrange: a complete run with two reviewable mappings, so both controls are on the page.
    serve();
    renderRoute("/app/journey/review");
    fireEvent.click(await screen.findByRole("button", { name: "Start the analyses" }));
    await screen.findByRole("region", { name: "Candidate mappings" });

    // Act
    const documented = await screen.findByRole("button", {
      name: `Review this mapping for ${SKILL_ID}`,
    });
    const selfReported = screen.getByRole("button", {
      name: `Review this mapping for ${SELF_SKILL_ID}`,
    });

    // Assert: each accessible name starts with the visible label, so a speech-input user can say
    // what the control shows (axe label-content-name-mismatch), and the skill keeps the two apart.
    expect(documented.textContent).toBe("Review this mapping");
    expect(documented.getAttribute("aria-label")).toBe(`Review this mapping for ${SKILL_ID}`);
    expect(selfReported.getAttribute("aria-label")).not.toBe(
      documented.getAttribute("aria-label"),
    );

    // Act: choose the self-reported mapping.
    fireEvent.click(selfReported);

    // Assert: the decision form opens for the chosen mapping, and its control now says so with a
    // close label that also begins with the visible text.
    await screen.findByRole("region", { name: "Your review of this mapping" });
    expect(selfReported.getAttribute("aria-expanded")).toBe("true");
    expect(documented.getAttribute("aria-expanded")).toBe("false");
    expect(selfReported.textContent).toBe("Close this mapping");
    expect(selfReported.getAttribute("aria-label")).toBe(`Close this mapping for ${SELF_SKILL_ID}`);
  });

  it("mounts the form on the saved review and re-reads the committed version", async () => {
    // Arrange: a previous review already left the documented mapping at version 2 with a profile,
    // and after the commit the page's re-read reports a version even newer than the commit's.
    const note = "Synthetic note: I agree with this mapping.";
    let reads = 0;
    const recorder = serve({
      reviewRead: () => {
        reads += 1;
        return jsonResponse(
          200,
          successBody(
            reads === 1
              ? storedReview(DOCUMENTED_GAP_ID, 2, {
                  profile_id: REVIEWED_PROFILE_ID,
                  profile_version: 1,
                })
              : storedReview(DOCUMENTED_GAP_ID, 4, {
                  profile_id: REVIEWED_PROFILE_ID,
                  profile_version: 3,
                }),
          ),
        );
      },
      reviewWrite: () =>
        jsonResponse(
          200,
          successBody({
            schema_version: 1,
            intent: "confirm",
            replayed: false,
            analysis_version: 3,
            profile_version: 2,
          }),
        ),
    });
    renderRoute("/app/journey/review");
    fireEvent.click(await screen.findByRole("button", { name: "Start the analyses" }));
    await screen.findByRole("region", { name: "Candidate mappings" });

    // Assert: opening the page does not read or write a decision by itself.
    expect(recorder.reviewReads).toHaveLength(0);
    expect(recorder.reviewWrites).toHaveLength(0);

    // Act: open one mapping, which reads its saved review and never submits.
    fireEvent.click(screen.getByRole("button", { name: `Review this mapping for ${SKILL_ID}` }));
    const form = await screen.findByRole("region", { name: "Your review of this mapping" });
    expect(recorder.reviewReads.map((read) => read.url)).toEqual([
      reviewPathOf(DOCUMENTED_GAP_ID),
    ]);
    expect(recorder.reviewWrites).toHaveLength(0);
    // The form is stated against the saved review, not against the finding's minted version.
    expect(within(form).getByText("Analysis version").nextElementSibling?.textContent).toBe("2");
    expect(within(form).getByText("Profile version").nextElementSibling?.textContent).toBe("1");

    // Act: state a confirm in the learner's own words and send it.
    fireEvent.change(within(form).getByLabelText("Your reason"), { target: { value: note } });
    fireEvent.click(within(form).getByRole("button", { name: "Send this decision" }));

    // Assert: the decision is the form's own request, stated against the read versions.
    await waitFor(() => {
      expect(recorder.reviewWrites).toHaveLength(1);
    });
    const write = recorder.reviewWrites[0];
    const body = bodyOf(write);
    expect(body.intent).toBe("confirm");
    expect(body.note).toBe(note);
    expect(body.gap_id).toBe(DOCUMENTED_GAP_ID);
    expect(body.expected_version).toBe(2);
    expect(body.profile_id).toBe(REVIEWED_PROFILE_ID);
    expect(body.expected_profile_version).toBe(1);
    expect(write?.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(UUID_PATTERN.test(write?.headers.get("Idempotency-Key") ?? "")).toBe(true);

    // Assert: the page re-read the saved review and the form it mounts next is stated against it.
    await waitFor(() => {
      expect(recorder.reviewReads).toHaveLength(2);
    });
    expect(recorder.reviewWrites).toHaveLength(1);
    const reRead = await screen.findByRole("region", { name: "Your review of this mapping" });
    expect(within(reRead).getByText("Analysis version").nextElementSibling?.textContent).toBe("4");
    expect(within(reRead).getByText("Profile version").nextElementSibling?.textContent).toBe("3");
    expect(screen.getByText(/Committed analysis version 3, profile version 2/)).toBeDefined();
  });

  it("keeps the unsaved edit on a stale decision and reloads only when asked", async () => {
    // Arrange: the first decision asserts version 1, which the server has already moved on.
    const note = "Synthetic note kept across the stale refusal.";
    let reads = 0;
    const recorder = serve({
      reviewRead: () => {
        reads += 1;
        return jsonResponse(
          200,
          successBody(storedReview(DOCUMENTED_GAP_ID, reads === 1 ? 1 : 2, null)),
        );
      },
      reviewWrite: (request) => {
        const expected = bodyOf(request).expected_version;
        if (expected === 1) {
          return jsonResponse(
            409,
            failureBody("STALE_VERSION", "The saved review moved on from the version you sent.", {
              details: { expected_version: 1, actual_version: 2 },
            }),
          );
        }
        return defaultReviewWrite(request);
      },
    });
    renderRoute("/app/journey/review");
    fireEvent.click(await screen.findByRole("button", { name: "Start the analyses" }));
    await screen.findByRole("region", { name: "Candidate mappings" });
    fireEvent.click(screen.getByRole("button", { name: `Review this mapping for ${SKILL_ID}` }));
    const form = await screen.findByRole("region", { name: "Your review of this mapping" });
    fireEvent.change(within(form).getByLabelText("Your reason"), { target: { value: note } });
    fireEvent.click(within(form).getByRole("button", { name: "Send this decision" }));

    // Assert: both versions are explained, the edit is untouched and nothing reloaded on its own.
    await within(form).findByText(/This form sent version 1/);
    expect(within(form).getByText(/The saved review is now version 2/)).toBeDefined();
    expect(valueOf(within(form).getByLabelText("Your reason"))).toBe(note);
    expect(recorder.reviewReads).toHaveLength(1);
    expect(recorder.reviewWrites).toHaveLength(1);

    // Act: the deliberate reload, which reads and submits nothing.
    fireEvent.click(within(form).getByRole("button", { name: "Reload the saved review" }));
    await waitFor(() => {
      expect(recorder.reviewReads).toHaveLength(2);
    });
    expect(recorder.reviewWrites).toHaveLength(1);
    await waitFor(() => {
      expect(within(form).getByText("Analysis version").nextElementSibling?.textContent).toBe("2");
    });
    expect(valueOf(within(form).getByLabelText("Your reason"))).toBe(note);

    // Act: reply the preserved decision against the version the reload reported.
    fireEvent.click(within(form).getByRole("button", { name: "Send this decision" }));
    await waitFor(() => {
      expect(recorder.reviewWrites).toHaveLength(2);
    });
    const retried = bodyOf(recorder.reviewWrites[1]);
    expect(retried.expected_version).toBe(2);
    expect(retried.note).toBe(note);
    expect(recorder.reviewWrites[1]?.headers.get("Idempotency-Key")).not.toBe(
      recorder.reviewWrites[0]?.headers.get("Idempotency-Key"),
    );
  });

  it("offers a self-reported claim for a correction and sends it pinned to the version read", async () => {
    // Arrange: the self-reported finding carries the only claim a correction may cite.
    const note = "Synthetic correction in my own words.";
    const recorder = serve();
    renderRoute("/app/journey/review");
    fireEvent.click(await screen.findByRole("button", { name: "Start the analyses" }));
    await screen.findByRole("region", { name: "Candidate mappings" });
    fireEvent.click(screen.getByRole("button", { name: `Review this mapping for ${SELF_SKILL_ID}` }));
    const form = await screen.findByRole("region", { name: "Your review of this mapping" });

    // Act: state a correction with the claim the finding pinned.
    fireEvent.click(within(form).getByRole("radio", { name: "Correct my statement" }));
    fireEvent.change(within(form).getByLabelText("The statement your correction makes"), {
      target: { value: "partially_supported" },
    });
    fireEvent.click(within(form).getByLabelText(new RegExp(SELF_CLAIM_ID)));
    fireEvent.change(within(form).getByLabelText("The change in your own words"), {
      target: { value: note },
    });
    fireEvent.click(within(form).getByRole("button", { name: "Send this decision" }));

    // Assert: the request carries the learner's statement and the pinned claim reference.
    await waitFor(() => {
      expect(recorder.reviewWrites).toHaveLength(1);
    });
    const body = bodyOf(recorder.reviewWrites[0]);
    expect(body.intent).toBe("correct");
    expect(body.classification).toBe("partially_supported");
    expect(body.claim_refs).toEqual([{ schema_version: 1, id: SELF_CLAIM_ID, version: 2 }]);
    expect(body.gap_id).toBe(SELF_GAP_ID);
    expect(body.expected_version).toBe(1);
    expect(body.expected_profile_version).toBeNull();
    const profileId = body.profile_id;
    if (typeof profileId !== "string") {
      throw new Error("the decision carried no profile identifier");
    }
    expect(
      /^profile:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(profileId),
    ).toBe(true);
    expect(body.note).toBe(note);
  });

  it("mints the first decision's profile in the contract's uuid7 grammar and keeps it", async () => {
    // Arrange: no review of either mapping exists yet, so the page must name the profile its own
    // first decision creates, in the one layout the `profile:` grammar accepts.
    const note = "Synthetic first decision on a fresh account.";
    const recorder = serve();
    renderRoute("/app/journey/review");
    fireEvent.click(await screen.findByRole("button", { name: "Start the analyses" }));
    await screen.findByRole("region", { name: "Candidate mappings" });

    // Act: open a mapping whose saved review reports no profile and send the first decision.
    fireEvent.click(screen.getByRole("button", { name: `Review this mapping for ${SKILL_ID}` }));
    const form = await screen.findByRole("region", { name: "Your review of this mapping" });
    fireEvent.change(within(form).getByLabelText("Your reason"), { target: { value: note } });
    fireEvent.click(within(form).getByRole("button", { name: "Send this decision" }));

    // Assert: the body asserts no profile version and carries an identifier the grammar accepts.
    await waitFor(() => {
      expect(recorder.reviewWrites).toHaveLength(1);
    });
    const body = bodyOf(recorder.reviewWrites[0]);
    expect(body.expected_profile_version).toBeNull();
    const profileId = body.profile_id;
    if (typeof profileId !== "string") {
      throw new Error("the first decision carried no profile identifier");
    }
    expect(profileId).toMatch(PROFILE_ID_PATTERN);
    // The two digits the grammar fixes are where the layout puts them, which a version 4 cannot be.
    // The type prefix shifts every offset, so the UUID is read without it first.
    const uuid = profileId.slice("profile:".length);
    expect(uuid.charAt(14)).toBe("7");
    expect("89ab").toContain(uuid.charAt(19));

    // Act: state the first decision of the other mapping, which is the same page session.
    fireEvent.click(
      screen.getByRole("button", { name: `Review this mapping for ${SELF_SKILL_ID}` }),
    );
    const otherForm = await screen.findByRole("region", { name: "Your review of this mapping" });
    fireEvent.change(within(otherForm).getByLabelText("Your reason"), {
      target: { value: note },
    });
    fireEvent.click(within(otherForm).getByRole("button", { name: "Send this decision" }));

    // Assert: the mint is the page session's, so the second first decision names the same profile.
    await waitFor(() => {
      expect(recorder.reviewWrites).toHaveLength(2);
    });
    const second = bodyOf(recorder.reviewWrites[1]);
    expect(second.gap_id).toBe(SELF_GAP_ID);
    expect(second.expected_profile_version).toBeNull();
    expect(second.profile_id).toBe(profileId);
  });

  it("shows an idempotency conflict distinctly and keeps the decision on the form", async () => {
    // Arrange: the key already committed another request, which is not a stale version.
    const note = "Synthetic note kept across the conflicting key.";
    const recorder = serve({
      reviewWrite: () =>
        jsonResponse(
          409,
          failureBody(
            "IDEMPOTENCY_CONFLICT",
            "This replay key already committed a different request.",
          ),
        ),
    });
    renderRoute("/app/journey/review");
    fireEvent.click(await screen.findByRole("button", { name: "Start the analyses" }));
    await screen.findByRole("region", { name: "Candidate mappings" });
    fireEvent.click(screen.getByRole("button", { name: `Review this mapping for ${SKILL_ID}` }));
    const form = await screen.findByRole("region", { name: "Your review of this mapping" });
    fireEvent.change(within(form).getByLabelText("Your reason"), { target: { value: note } });
    fireEvent.click(within(form).getByRole("button", { name: "Send this decision" }));

    // Assert: the conflict is explained as a spent key, with the draft still on the form.
    await within(form).findByText(/replay key had already committed a different request/);
    expect(within(form).queryByText(/This form sent version/)).toBeNull();
    expect(valueOf(within(form).getByLabelText("Your reason"))).toBe(note);

    // Act: sending again starts a new attempt, which is a new key rather than a replay.
    fireEvent.click(within(form).getByRole("button", { name: "Send this decision" }));
    await waitFor(() => {
      expect(recorder.reviewWrites).toHaveLength(2);
    });
    expect(recorder.reviewWrites[1]?.headers.get("Idempotency-Key")).not.toBe(
      recorder.reviewWrites[0]?.headers.get("Idempotency-Key"),
    );
  });

  it("focuses a failed saved-review read and opens the form when the retry succeeds", async () => {
    // Arrange: the first saved-review read is refused, the retry succeeds.
    let reads = 0;
    const recorder = serve({
      reviewRead: () => {
        reads += 1;
        return reads === 1
          ? jsonResponse(
              503,
              failureBody("SOURCE_UNAVAILABLE", "The saved review is unavailable.", {
                retryable: true,
              }),
            )
          : jsonResponse(200, successBody(storedReview(DOCUMENTED_GAP_ID, 1, null)));
      },
    });
    renderRoute("/app/journey/review");
    fireEvent.click(await screen.findByRole("button", { name: "Start the analyses" }));
    await screen.findByRole("region", { name: "Candidate mappings" });
    fireEvent.click(screen.getByRole("button", { name: `Review this mapping for ${SKILL_ID}` }));

    // Assert: the failure is a focused alert with its typed code and no form or decision.
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText(/SOURCE_UNAVAILABLE/)).toBeDefined();
    await waitFor(() => {
      expect(document.activeElement).toBe(alert);
    });
    expect(recorder.reviewWrites).toHaveLength(0);
    expect(
      screen.queryByRole("region", { name: "Your review of this mapping" }),
    ).toBeNull();

    // Act: the retry reads the saved review and opens the form against it.
    fireEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    const form = await screen.findByRole("region", { name: "Your review of this mapping" });
    expect(within(form).getByText("Analysis version").nextElementSibling?.textContent).toBe("1");
    expect(recorder.reviewReads).toHaveLength(2);
    expect(recorder.reviewWrites).toHaveLength(0);
  });

  it("reads the requirements of a partial job run but issues no gap start", async () => {
    // Arrange: the job run committed a partial result, so it cannot supply a side of the gap run.
    const recorder = serve({
      jobStatus: () =>
        statusResponse(JOB_RUN_ID, "analyse_job", {
          status: "partial",
          result_available: true,
          resumable: false,
        }),
    });
    renderRoute("/app/journey/review");

    // Act
    fireEvent.click(await screen.findByRole("button", { name: "Start the analyses" }));
    const requirements = await screen.findByRole("region", { name: "Requirements" });
    await within(requirements).findByText(/This analysis is partial/);

    // Assert: only the job start ran, and no gap start or gap read was issued.
    expect(recorder.starts.map(kindOf)).toEqual(["job"]);
    expect(recorder.gaps).toHaveLength(0);
    expect(screen.queryByRole("region", { name: "Candidate mappings" })).toBeNull();
    await expectAnnouncement(/gap analysis was not started/);
  });

  it("renders the normal missing-journey state when the input route answers 404", async () => {
    // Arrange: the list reports the journey, but its saved inputs are not available.
    serve({
      inputs: () =>
        jsonResponse(404, failureBody("NOT_FOUND", "The requested record is not available.")),
    });

    // Act
    renderRoute("/app/journey/review");

    // Assert: the page states the journey is gone and offers the way back, with no start control.
    const alert = await screen.findByRole("alert");
    expect(within(alert).getByText("The journey is no longer available")).toBeDefined();
    expect(within(alert).getByRole("link", { name: "Open your journey" })).toBeDefined();
    expect(screen.queryByRole("button", { name: "Start the analyses" })).toBeNull();
  });

  it("redirects a signed-out visitor to the sign-in page through the route guard", async () => {
    // Arrange: the session route answers the documented unauthenticated failure.
    vi.stubGlobal(
      "fetch",
      stubFetch([
        { path: "/api/v1/meta", respond: metaResponse },
        {
          path: "/api/v1/auth/session",
          respond: () =>
            jsonResponse(401, failureBody("UNAUTHENTICATED", "Sign in to continue.")),
        },
      ]),
    );

    // Act
    renderRoute("/app/journey/review");

    // Assert: the guard replaces the page with the sign-in form and no review control is rendered.
    await screen.findByRole("heading", { name: /sign in/i });
    expect(screen.queryByRole("heading", { name: "Review the analysis" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Start the analyses" })).toBeNull();
  });
});
