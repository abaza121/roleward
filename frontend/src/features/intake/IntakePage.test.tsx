import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { InputMetadata, SavedInput, SourcePreview, StoredInput } from "../../api/i1Inputs";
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
 * Page tests for the intake step, mounted on the real route table.
 *
 * Every value is synthetic: the addresses use the reserved `.test` domain, the texts describe one
 * invented practice project, and the hashes are repeated digits rather than digests of anything. The
 * stubs answer the input routes in the envelope shapes the contract publishes and keep the state a
 * real server would keep, so an assertion is about the page's behaviour rather than a hand-built
 * document.
 *
 * The claims these tests make are the card's acceptance criteria: the session's CSRF token and one
 * replay key per draft, a draft that survives every refusal, a refresh that restores metadata only,
 * a preview that is rebuilt only on an explicit request, and focus that follows an error.
 */

/** Path of the one journey the session sees, as the client builds it. */
const JOURNEY_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}`;

/** Path of that journey's input collection. */
const INPUTS_PATH = `${JOURNEY_PATH}/inputs`;

/** Path of the PDF preview route. */
const PREVIEW_PATH = `${INPUTS_PATH}/pdf-preview`;

/** Synthetic advert locator used by the URL tests. */
const JOB_URL = "https://jobs.example.test/synthetic-advert";

/** Synthetic job advert text used by the paste tests. */
const JOB_TEXT = "Synthetic advert: build deterministic fixtures for one practice service.";

/** Synthetic experience text used by the paste tests. */
const EXPERIENCE_TEXT = "Synthetic experience: maintained one fixture pipeline and its contracts.";

/** Edited preview text, different from what the service extracted. */
const EDITED_EXPERIENCE = "Synthetic experience edited after the preview was read.";

/** Hash the service reports for a pasted job text. */
const JOB_HASH = "1".repeat(64);

/** Hash the service reports for pasted experience. */
const EXPERIENCE_HASH = "2".repeat(64);

/** Hash the service reports for the extracted preview text. */
const PREVIEW_HASH = "3".repeat(64);

/** Identifier of the one input a refresh finds already saved. */
const SAVED_INPUT_ID = "source:01a24276-7600-71e9-a083-f932b7e2d6f1";

/** Identifier of the second saved input a refresh finds. */
const SAVED_EXPERIENCE_ID = "source:01a24276-7600-71e9-a083-f932b7e2d6f2";

/** Exact stored text the read route returns for `SAVED_INPUT_ID`. */
const SAVED_TEXT = "Synthetic stored advert text, exactly as the snapshot recorded it.";

/** UUID shape a replay key must have; the server accepts any URL-safe identifier of that length. */
const UUID_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;

/** One parsed request body, typed as the object the assertions read. */
type JsonBody = Record<string, unknown>;

/**
 * Builds the path of one stored input, encoded as the client encodes it.
 * @param inputId Identifier from the metadata list.
 * @returns The concrete path a read is sent to.
 */
function inputPath(inputId: string): string {
  return `${INPUTS_PATH}/${encodeURIComponent(inputId)}`;
}

/**
 * Reads one parsed request body as an object.
 * @param request Recorded request.
 * @returns The body, typed for member access.
 */
function bodyOf(request: StubbedRequest): JsonBody {
  const body = request.body;
  if (typeof body !== "object" || body === null || Array.isArray(body)) {
    throw new Error("the request did not carry a JSON object body");
  }
  return body as JsonBody;
}

/**
 * Reads one string member of a recorded request body.
 * @param request Recorded request.
 * @param key Member name.
 * @returns The submitted string.
 */
function stringMember(request: StubbedRequest, key: string): string {
  const value = bodyOf(request)[key];
  if (typeof value !== "string") {
    throw new Error(`the request body member ${key} was not a string`);
  }
  return value;
}

/**
 * Builds one metadata entry as the list route publishes it.
 * @param overrides Members to replace in the default entry.
 * @returns The metadata entry.
 */
function inputMetadata(overrides: Partial<InputMetadata> = {}): InputMetadata {
  return {
    schema_version: 1,
    input_id: SAVED_INPUT_ID,
    version: 1,
    kind: "job_text",
    title: "Pasted job advert",
    publisher: null,
    applicability: "the job this journey targets",
    visibility: "journey_private",
    content_hash: JOB_HASH,
    byte_count: 96,
    created_at: "2026-12-05T09:00:00Z",
    ...overrides,
  };
}

/**
 * Builds the preview document the preview route answers with.
 * @param overrides Members to replace in the default document.
 * @returns The non-authoritative preview.
 */
function sourcePreview(overrides: Partial<SourcePreview> = {}): SourcePreview {
  return {
    schema_version: 1,
    authoritative: false,
    text: "Synthetic preview text carried by one page.",
    pages: [{ schema_version: 1, page_number: 1, start: 0, end: 43 }],
    page_count: 1,
    parser: "pypdf 7.2.0",
    byte_count: 43,
    content_hash: PREVIEW_HASH,
    ...overrides,
  };
}

/**
 * Builds one synthetic PDF file; jsdom never reads the bytes.
 * @returns A file the PDF control accepts as a selection.
 */
function syntheticPdf(): File {
  return new File(["%PDF-1.7 synthetic fixture"], "synthetic-profile.pdf", {
    type: "application/pdf",
  });
}

/** One in-memory input server, shared by the answers of one test. */
type IntakeServer = {
  /** Metadata the list route reports, in the order it reports them. */
  inputs: InputMetadata[];
  /** Exact text per input identifier, so a read answers what the snapshot holds. */
  texts: Map<string, string>;
  /** Saves the page sent, in order. */
  writes: StubbedRequest[];
  /** Preview requests the page sent, in order. */
  previews: StubbedRequest[];
  /** Reads of one input's exact text, in order. */
  reads: StubbedRequest[];
  /** Snapshots already committed per replay key, so a replayed attempt is answered, not re-written. */
  committed: Map<string, SavedInput>;
  /** Number of times the saved-input list was read. */
  listReads: number;
  /** Number of times the journey list was read. */
  journeyReads: number;
  /** Answer a job locator save gets, or `null` to answer normally. */
  urlAnswer: Response | null;
  /** Drops the next pasted-job save with a transport failure. */
  dropJobOnce: boolean;
  /** Overrides the saved-input list answer when a test needs a failure. */
  listAnswer: (() => Response) | null;
  /** Overrides the preview answer when a test needs a refusal. */
  previewAnswer: (() => Response) | null;
};

/**
 * Builds an empty server state.
 * @returns A server with no saved input.
 */
function emptyServer(): IntakeServer {
  return {
    inputs: [],
    texts: new Map(),
    writes: [],
    previews: [],
    reads: [],
    committed: new Map(),
    listReads: 0,
    journeyReads: 0,
    urlAnswer: null,
    dropJobOnce: false,
    listAnswer: null,
    previewAnswer: null,
  };
}

/**
 * Builds a server already holding one saved job text and one read route for it.
 * @returns A server that a refresh restores.
 */
function serverWithSavedInput(): IntakeServer {
  const server = emptyServer();
  server.inputs = [inputMetadata()];
  server.texts.set(SAVED_INPUT_ID, SAVED_TEXT);
  return server;
}

/**
 * Derives the metadata entry a committed snapshot appears as in the list.
 * @param saved The committed snapshot.
 * @returns The list entry for the same input.
 */
function metadataOf(saved: SavedInput): InputMetadata {
  return {
    schema_version: 1,
    input_id: saved.source_id,
    version: saved.version,
    kind: saved.kind,
    title: saved.title,
    publisher: null,
    applicability: saved.applicability,
    visibility: "journey_private",
    content_hash: saved.content_hash,
    byte_count: saved.byte_count,
    created_at: saved.created_at,
  };
}

/**
 * Answers one save the way the route does: it commits a snapshot and reports it.
 * @param server Server state the answer advances.
 * @param request Recorded save request.
 * @returns The committed snapshot, or a scripted refusal or transport failure.
 */
function createAnswer(server: IntakeServer, request: StubbedRequest): Response | Promise<Response> {
  server.writes.push(request);
  const body = bodyOf(request);
  const isLocator = typeof body.url === "string";
  // A scripted locator refusal answers with the failure envelope, exactly as the route does.
  if (isLocator && server.urlAnswer !== null) {
    return server.urlAnswer;
  }
  // A dropped connection is a rejected promise, not an envelope: the client cannot know if the
  // write landed, which is what makes the replay-key assertion meaningful.
  if (!isLocator && body.kind === "job_text" && server.dropJobOnce) {
    server.dropJobOnce = false;
    return Promise.reject(new Error("the connection dropped"));
  }
  // A real save commits a snapshot and the next list read reports it, so the page's refresh path is
  // exercised rather than answered from a fixture that never changes. A repeated key replays the
  // first commit instead of writing a second row, which is the rule the page's keys rely on.
  const idempotencyKey = request.headers.get("Idempotency-Key") ?? "";
  const replayed = server.committed.get(idempotencyKey);
  if (replayed !== undefined) {
    return jsonResponse(201, successBody(replayed));
  }
  const saved: SavedInput = {
    schema_version: 1,
    source_id: `source:01a24276-7600-71e9-a083-f932b7e2d7${String(server.writes.length).padStart(2, "0")}`,
    version: 1,
    kind: stringMember(request, "kind"),
    title: stringMember(request, "title"),
    locator: `paste:${JOURNEY_ID}`,
    applicability: stringMember(request, "applicability"),
    content_hash: body.kind === "job_text" ? JOB_HASH : EXPERIENCE_HASH,
    byte_count: 96,
    created_at: "2026-12-05T09:05:00Z",
    replayed: false,
    lineage: null,
  };
  server.inputs = [...server.inputs, metadataOf(saved)];
  server.committed.set(idempotencyKey, saved);
  return jsonResponse(201, successBody(saved));
}

/**
 * Answers one preview request with the fixture preview, or a scripted refusal.
 * @param server Server state the answer advances.
 * @param request Recorded preview request.
 * @returns The preview envelope, or the scripted refusal.
 */
function previewAnswer(server: IntakeServer, request: StubbedRequest): Response {
  server.previews.push(request);
  if (server.previewAnswer !== null) {
    return server.previewAnswer();
  }
  return jsonResponse(200, successBody(sourcePreview()));
}

/**
 * Answers one read of an input's exact text.
 * @param server Server state the answer reads.
 * @param inputId Identifier the read asked for.
 * @returns The stored input document.
 */
function readAnswer(server: IntakeServer, inputId: string): Response {
  const metadata = server.inputs.find((entry) => entry.input_id === inputId);
  const text = server.texts.get(inputId);
  if (metadata === undefined || text === undefined) {
    return jsonResponse(404, failureBody("NOT_FOUND", "The requested record is not available."));
  }
  const stored: StoredInput = {
    ...metadata,
    authoritative: true,
    publisher: metadata.publisher,
    locator: `paste:${JOURNEY_ID}`,
    text,
  };
  return jsonResponse(200, successBody(stored));
}

/**
 * Builds the stub table for one in-memory input server.
 * @param server State every answer reads and advances.
 * @returns The answers `stubFetch` matches by method and path.
 */
function intakeStubs(server: IntakeServer): ApiStub[] {
  return [
    // The shell's own handshake: build metadata and the session the guard reads.
    { path: "/api/v1/meta", respond: metaResponse },
    { path: "/api/v1/auth/session", respond: () => sessionResponse() },
    // The journey list is what the page proves its journey identifier from.
    {
      path: "/api/v1/journeys",
      respond: () => {
        server.journeyReads += 1;
        return jsonResponse(
          200,
          successBody({ schema_version: 1, journeys: [journeySummary()] }),
        );
      },
    },
    // The refresh path: metadata only, whatever the server state holds right now.
    {
      path: INPUTS_PATH,
      respond: () => {
        server.listReads += 1;
        if (server.listAnswer !== null) {
          return server.listAnswer();
        }
        return jsonResponse(200, successBody({ schema_version: 1, inputs: server.inputs }));
      },
    },
    // The two unsafe routes, and one read per input the server state already holds.
    {
      path: INPUTS_PATH,
      method: "POST",
      respond: (request) => createAnswer(server, request),
    },
    {
      path: PREVIEW_PATH,
      method: "POST",
      respond: (request) => previewAnswer(server, request),
    },
    ...server.inputs.map((input) => ({
      path: inputPath(input.input_id),
      respond: (request: StubbedRequest) => {
        server.reads.push(request);
        return readAnswer(server, input.input_id);
      },
    })),
  ];
}

/**
 * Installs one in-memory input server as the page's fetch implementation.
 * @param server Server state the answers read and advance.
 * @returns The same state, for assertions in the test body.
 */
function serve(server: IntakeServer): IntakeServer {
  vi.stubGlobal("fetch", stubFetch(intakeStubs(server)));
  return server;
}

/**
 * Waits for one recorded collection to reach an expected length.
 * @param collection Recorded requests a test observes.
 * @param count Expected number of requests.
 */
async function expectCount(collection: readonly StubbedRequest[], count: number): Promise<void> {
  await waitFor(() => {
    expect(collection).toHaveLength(count);
  }, { timeout: 4000 });
}

/** Chooses the pasted-text job mode. */
function chooseJobPaste(): void {
  fireEvent.click(screen.getByRole("radio", { name: "By pasting the advert text" }));
}

/**
 * Types a job advert into the paste control.
 * @param value Text to enter; the synthetic advert when omitted.
 */
function typeJobText(value: string = JOB_TEXT): void {
  fireEvent.change(screen.getByLabelText("Job advert text"), { target: { value } });
}

/**
 * Types a locator into the job URL control.
 * @param value Address to enter; the synthetic advert address when omitted.
 */
function typeJobUrl(value: string = JOB_URL): void {
  fireEvent.change(screen.getByLabelText("Job URL"), { target: { value } });
}

/**
 * Types experience text into its control.
 * @param value Text to enter; the synthetic experience when omitted.
 */
function typeExperience(value: string = EXPERIENCE_TEXT): void {
  fireEvent.change(screen.getByLabelText("Experience text"), { target: { value } });
}

/** Chooses the PDF experience mode and selects the synthetic file. */
function choosePdfFile(): void {
  fireEvent.click(screen.getByRole("radio", { name: "From a PDF" }));
  fireEvent.change(screen.getByLabelText("Experience PDF"), {
    target: { files: [syntheticPdf()] },
  });
}

/** Activates the form's one submit button. */
function submit(): void {
  fireEvent.click(screen.getByRole("button", { name: "Save these inputs" }));
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("IntakePage", () => {
  it("restores the saved input metadata on mount and rebuilds no preview", async () => {
    // Arrange: one saved job text and a second saved experience text, each with its own hash.
    const server = serve(serverWithSavedInput());
    server.inputs = [
      inputMetadata(),
      inputMetadata({
        input_id: SAVED_EXPERIENCE_ID,
        kind: "candidate_text",
        title: "Pasted experience",
        content_hash: EXPERIENCE_HASH,
        byte_count: 104,
      }),
    ];

    // Act
    renderRoute("/app/journey/inputs");

    // Assert: both entries' authoritative metadata is rendered, and no preview or text was fetched.
    await screen.findByRole("heading", { name: "Pasted experience" });
    const saved = screen.getByRole("region", { name: "Saved inputs" });
    expect(within(saved).getByRole("heading", { name: "Pasted job advert" })).toBeDefined();
    expect(within(saved).getByRole("heading", { name: "Pasted experience" })).toBeDefined();
    expect(within(saved).getByText("job_text")).toBeDefined();
    expect(within(saved).getByText("candidate_text")).toBeDefined();
    expect(within(saved).getByText(JOB_HASH)).toBeDefined();
    expect(within(saved).getByText(EXPERIENCE_HASH)).toBeDefined();
    expect(server.previews).toHaveLength(0);
    expect(server.reads).toHaveLength(0);
    expect(screen.getByRole("heading", { level: 2, name: "Your job and experience" })).toBeDefined();
  });

  it("saves pasted job and experience text with the session token and one key per draft", async () => {
    // Arrange
    const server = serve(emptyServer());

    // Act
    renderRoute("/app/journey/inputs");
    await screen.findByRole("heading", { level: 2, name: "Your job and experience" });
    chooseJobPaste();
    typeJobText();
    typeExperience();
    submit();

    // Assert: one save per half, each carrying the same-origin CSRF header and its own replay key.
    await expectCount(server.writes, 2);
    const jobWrite = server.writes[0];
    const experienceWrite = server.writes[1];
    if (jobWrite === undefined || experienceWrite === undefined) {
      throw new Error("both saves were expected");
    }
    expect(stringMember(jobWrite, "kind")).toBe("job_text");
    expect(stringMember(jobWrite, "text")).toBe(JOB_TEXT);
    expect(stringMember(jobWrite, "title")).toBe("Pasted job advert");
    expect(stringMember(experienceWrite, "kind")).toBe("candidate_text");
    expect(stringMember(experienceWrite, "text")).toBe(EXPERIENCE_TEXT);
    expect(jobWrite.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(experienceWrite.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(jobWrite.headers.get("Idempotency-Key") ?? "").toMatch(UUID_PATTERN);
    expect(experienceWrite.headers.get("Idempotency-Key") ?? "").toMatch(UUID_PATTERN);
    expect(jobWrite.headers.get("Idempotency-Key")).not.toBe(
      experienceWrite.headers.get("Idempotency-Key"),
    );

    // Assert: both halves announce their saved title, and the metadata list is read again for each.
    await screen.findByText("Saved as a private job source titled “Pasted job advert”.");
    await screen.findByText("Saved as a private experience source titled “Pasted experience”.");
    await waitFor(() => {
      expect(server.listReads).toBe(3);
    });
  });

  it("resolves a job locator instead of pasting it and reports the committed metadata", async () => {
    // Arrange
    const server = serve(emptyServer());

    // Act
    renderRoute("/app/journey/inputs");
    await screen.findByRole("heading", { level: 2, name: "Your job and experience" });
    typeJobUrl();
    typeExperience();
    submit();

    // Assert: the locator travels as `url`, never as `text`, and the save is replay-keyed.
    await expectCount(server.writes, 2);
    const jobWrite = server.writes[0];
    if (jobWrite === undefined) {
      throw new Error("the job save was expected");
    }
    expect(bodyOf(jobWrite).url).toBe(JOB_URL);
    expect(bodyOf(jobWrite).text).toBeUndefined();
    expect(stringMember(jobWrite, "title")).toBe("Job advert from a URL");
    await screen.findByRole("heading", { name: "Job advert from a URL" });
    const saved = screen.getByRole("region", { name: "Saved inputs" });
    expect(within(saved).getByRole("heading", { name: "Job advert from a URL" })).toBeDefined();
  });

  it("keeps the typed address and offers the paste fallback when the locator is refused", async () => {
    // Arrange: the acquisition refusal is deterministic, so no retry of the same address is offered.
    const server = serve(emptyServer());
    server.urlAnswer = jsonResponse(
      503,
      failureBody("SOURCE_UNAVAILABLE", "the page could not be reached", { retryable: false }),
    );

    // Act
    renderRoute("/app/journey/inputs");
    await screen.findByRole("heading", { level: 2, name: "Your job and experience" });
    typeJobUrl();
    typeExperience();
    submit();

    // Assert: the refusal is an alert with the server's own message, the address stays, and the
    // fallback is offered without a pointless retry.
    const refusal = await screen.findByRole("alert");
    expect(within(refusal).getByText("the page could not be reached")).toBeDefined();
    expect(within(refusal).getByText("The page could not be reached.")).toBeDefined();
    expect(screen.getByLabelText<HTMLInputElement>("Job URL").value).toBe(JOB_URL);
    expect(within(refusal).queryByRole("button", { name: "Try again" })).toBeNull();
    fireEvent.click(within(refusal).getByRole("button", { name: "Paste the job text instead" }));

    // Assert: the paste alternative is visible, focused and empty, and the address is still there.
    expect(document.activeElement).toBe(screen.getByLabelText("Job advert text"));
    expect(screen.getByLabelText<HTMLInputElement>("Job URL").value).toBe(JOB_URL);

    // Assert: the pasted draft is a new submission, so it presents a fresh replay key.
    typeJobText();
    submit();
    await expectCount(server.writes, 4);
    const refusedWrite = server.writes[0];
    const pastedWrite = server.writes[2];
    if (refusedWrite === undefined || pastedWrite === undefined) {
      throw new Error("both job saves were expected");
    }
    expect(stringMember(pastedWrite, "text")).toBe(JOB_TEXT);
    expect(pastedWrite.headers.get("Idempotency-Key")).not.toBe(
      refusedWrite.headers.get("Idempotency-Key"),
    );
  });

  it("keeps the draft, focuses the failure and reuses the replay key when a save is dropped", async () => {
    // Arrange: the first pasted save never reaches the server, so nothing is known about it.
    const server = serve(emptyServer());
    server.dropJobOnce = true;

    // Act
    renderRoute("/app/journey/inputs");
    await screen.findByRole("heading", { level: 2, name: "Your job and experience" });
    chooseJobPaste();
    typeJobText();
    typeExperience();
    submit();

    // Assert: the page announces the failure, focus moves to it, and the entered text stays.
    const failure = await screen.findByRole("alert");
    await waitFor(() => {
      expect(document.activeElement).toBe(failure);
    });
    expect(within(failure).getByText(/The request did not reach the server/)).toBeDefined();
    expect(screen.getByLabelText<HTMLTextAreaElement>("Job advert text").value).toBe(JOB_TEXT);

    // Act: the reader submits the same draft again.
    submit();

    // Assert: the retry presents the first attempt's key, so a commit that did land would replay.
    await expectCount(server.writes, 4);
    const droppedWrite = server.writes[0];
    const retriedWrite = server.writes[2];
    if (droppedWrite === undefined || retriedWrite === undefined) {
      throw new Error("both job saves were expected");
    }
    expect(stringMember(retriedWrite, "text")).toBe(JOB_TEXT);
    expect(retriedWrite.headers.get("Idempotency-Key")).toBe(
      droppedWrite.headers.get("Idempotency-Key"),
    );
    // Assert: the replayed save committed once, not twice, so the metadata list holds one entry.
    expect(server.inputs.filter((entry) => entry.kind === "job_text")).toHaveLength(1);
  });

  it("previews a chosen PDF, then commits the edited text with the preview's provenance", async () => {
    // Arrange
    const server = serve(emptyServer());

    // Act
    renderRoute("/app/journey/inputs");
    await screen.findByRole("heading", { level: 2, name: "Your job and experience" });
    chooseJobPaste();
    typeJobText();
    choosePdfFile();
    submit();

    // Assert: the preview was requested as a PDF body and nothing was saved by it.
    await expectCount(server.previews, 1);
    await screen.findByRole("heading", { name: "Preview of the extracted text" });
    const previewRequest = server.previews[0];
    if (previewRequest === undefined) {
      throw new Error("the preview request was expected");
    }
    expect(previewRequest.headers.get("Content-Type")).toBe("application/pdf");
    expect(previewRequest.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);

    // Act: the learner edits the extraction and confirms it explicitly.
    fireEvent.change(screen.getByLabelText("Extracted text (editable)"), {
      target: { value: EDITED_EXPERIENCE },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save this text" }));

    // Assert: the save carries the edited text, the server's own preview provenance and a key.
    await waitFor(() => {
      expect(server.writes).toHaveLength(2);
    });
    const experienceWrite = server.writes[1];
    if (experienceWrite === undefined) {
      throw new Error("the confirmed save was expected");
    }
    expect(stringMember(experienceWrite, "text")).toBe(EDITED_EXPERIENCE);
    const provenance = bodyOf(experienceWrite).preview;
    if (typeof provenance !== "object" || provenance === null) {
      throw new Error("the confirmation did not carry preview provenance");
    }
    expect((provenance as Record<string, unknown>).content_hash).toBe(PREVIEW_HASH);
    expect(experienceWrite.headers.get("Idempotency-Key") ?? "").toMatch(UUID_PATTERN);
    await screen.findByText(
      "Saved as a private experience source titled “Experience confirmed from a PDF preview”.",
    );
    const saved = screen.getByRole("region", { name: "Saved inputs" });
    expect(
      within(saved).getByRole("heading", { name: "Experience confirmed from a PDF preview" }),
    ).toBeDefined();
  });

  it("rebuilds a refused preview only when the learner retries", async () => {
    // Arrange: a scan that was unavailable is the one refusal a retry may survive.
    const server = serve(emptyServer());
    server.previewAnswer = () =>
      jsonResponse(
        503,
        failureBody("SOURCE_UNAVAILABLE", "the upload scan could not be completed", {
          retryable: true,
          details: { field: "scan" },
        }),
      );

    // Act
    renderRoute("/app/journey/inputs");
    await screen.findByRole("heading", { level: 2, name: "Your job and experience" });
    chooseJobPaste();
    typeJobText();
    choosePdfFile();
    submit();

    // Assert: exactly one preview ran, the file is still chosen, and the controls offer the retry.
    await expectCount(server.previews, 1);
    const refusal = await screen.findByRole("alert");
    expect(within(refusal).getByText("The file could not be scanned.")).toBeDefined();
    expect(within(refusal).getByText("the upload scan could not be completed")).toBeDefined();
    const fileInput = screen.getByLabelText<HTMLInputElement>("Experience PDF");
    expect(fileInput.files).toHaveLength(1);

    // Act
    fireEvent.click(within(refusal).getByRole("button", { name: "Try again" }));

    // Assert: the second attempt is the learner's explicit retry, and only that.
    await expectCount(server.previews, 2);
  });

  it("discards a cancelled preview but keeps the chosen file for the next attempt", async () => {
    // Arrange
    const server = serve(emptyServer());

    // Act
    renderRoute("/app/journey/inputs");
    await screen.findByRole("heading", { level: 2, name: "Your job and experience" });
    chooseJobPaste();
    typeJobText();
    choosePdfFile();
    submit();
    await screen.findByRole("heading", { name: "Preview of the extracted text" });

    // Act: cancelling discards the extraction only.
    fireEvent.click(screen.getByRole("button", { name: "Cancel preview" }));

    // Assert: the preview is gone, the file is still selected and nothing was saved.
    expect(screen.queryByRole("heading", { name: "Preview of the extracted text" })).toBeNull();
    expect(screen.getByLabelText<HTMLInputElement>("Experience PDF").files).toHaveLength(1);
    expect(server.writes).toHaveLength(1);

    // Assert: submitting again is the only way a new preview appears.
    submit();
    await expectCount(server.previews, 2);
  });

  it("reads one saved input's exact text only when the learner asks for it", async () => {
    // Arrange
    const server = serve(serverWithSavedInput());

    // Act
    renderRoute("/app/journey/inputs");
    const saved = await screen.findByRole("region", { name: "Saved inputs" });
    await within(saved).findByRole("heading", { name: "Pasted job advert" });
    expect(server.reads).toHaveLength(0);
    fireEvent.click(within(saved).getByRole("button", { name: "Show the saved text" }));

    // Assert: the exact stored text is rendered, focus moved to its panel, and the list did not
    // carry the text by itself.
    const text = await screen.findByLabelText<HTMLTextAreaElement>(
      "The exact stored text of Pasted job advert",
    );
    expect(text.value).toBe(SAVED_TEXT);
    expect(text.readOnly).toBe(true);
    await waitFor(() => {
      expect(document.activeElement).toBe(document.getElementById(`${SAVED_INPUT_ID}-text`));
    });
    expect(server.reads).toHaveLength(1);
    expect(server.reads[0]?.url).toBe(inputPath(SAVED_INPUT_ID));
  });

  it("renders the normal missing-journey state when the input route answers 404", async () => {
    // Arrange: the list route reports the journey, but its inputs are answered as not available.
    const server = serve(emptyServer());
    server.listAnswer = () =>
      jsonResponse(404, failureBody("NOT_FOUND", "The requested record is not available."));

    // Act
    renderRoute("/app/journey/inputs");

    // Assert: the page states the journey is gone, offers the way back, and renders no form.
    const missing = await screen.findByRole("alert");
    expect(within(missing).getByText("The journey is no longer available")).toBeDefined();
    expect(within(missing).getByRole("link", { name: "Open your journey" })).toBeDefined();
    expect(screen.queryByRole("heading", { level: 2, name: "Your job and experience" })).toBeNull();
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
    renderRoute("/app/journey/inputs");

    // Assert: the guard replaces the page with the sign-in form and no intake control is rendered.
    await screen.findByRole("heading", { name: /sign in/i });
    expect(screen.queryByRole("heading", { name: "Job and experience" })).toBeNull();
  });
});
