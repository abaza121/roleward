import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { SessionView } from "../../api/client";
import type {
  LearningNotebook,
  NotebookDocument,
  NotebookPreview,
  NotebookSelectionResult,
  NotebookSource,
  NotebookSourceReceipt,
  SourceSnapshot,
} from "../../api/notebook";
import { AppProviders } from "../../app/providers";
import {
  failureBody,
  jsonResponse,
  SESSION_VIEW,
  stubFetch,
  successBody,
} from "../../test/apiStubs";
import type { ApiStub, StubbedRequest } from "../../test/apiStubs";
import { SourcesPanel } from "./SourcesPanel";
import { SourceUpload } from "./SourceUpload";

/**
 * Component tests for the private source upload flow.
 *
 * Every value here is synthetic: the identifiers are invented, the note describes an invented
 * fixture front end, the publisher is a placeholder, the address uses the reserved `.test` domain
 * and the hashes are repeated digits rather than digests of anything. The fixtures are built as
 * the generated documents the routes publish, so a test fails on the flow's behaviour rather than
 * on a hand-built shape that drifted from the contract.
 *
 * The claims these tests make are the card's acceptance criteria: the three published entry
 * points and the PDF preview's typed query metadata, an editable preview that becomes a second
 * preview before it can be confirmed, the server's published refusal codes for a refused locator,
 * a malformed note and a refused document with its paste fallback, a draft that survives every
 * refusal, the journey-private label read from the receipt, and inclusion or exclusion through the
 * versioned notebook selection that never claims a deletion.
 * The sources panel is mounted beside the flow in one test, sharing its notebook read, to prove a
 * committed source is listed without its text.
 */

/** Journey the flow is opened for. */
const JOURNEY_ID = "journey:0190f3a0-0000-7000-8000-abcdefabcdef";

/** Activity the mounted sources panel prepares a pack for; this flow never prepares one. */
const ACTIVITY_ID = "activity:0190f3a0-1000-7000-8000-abcdefabcdef";

/** Objective the mounted sources panel serves. */
const OBJECTIVE_ID = "objective:0190f3a0-2000-7000-8000-abcdefabcdef";

/** Approved plan the notebook is pinned to. */
const PLAN_ID = "plan:0190f3a0-3000-7000-8000-abcdefabcdef";

/** Shared source the notebook already selects. */
const EXISTING_SOURCE_ID = "source:0190f3a0-4000-7000-8000-abcdefabcdef";

/** Journey-private source the confirmation commits. */
const CONFIRMED_SOURCE_ID = "source:0190f3a0-5000-7000-8000-abcdefabcdef";

/** First preview handle the text route returns. */
const PREVIEW_ID_ONE = "preview:0190f3a0-9000-7000-8000-000000000301";

/** Second preview handle the text route returns for an edit. */
const PREVIEW_ID_TWO = "preview:0190f3a0-9000-7000-8000-000000000302";

/** Hash of the first previewed text. */
const HASH_ONE = "a".repeat(64);

/** Hash of the edited text's second preview. */
const HASH_TWO = "b".repeat(64);

/** Notebook version the read returns, which a selection revision must assert. */
const NOTEBOOK_VERSION = 3;

/** Display title the flow records. */
const NOTE_TITLE = "Synthetic private note";

/** Private locator the flow records. */
const NOTE_LOCATOR = "note:synthetic-reading";

/** What the synthetic source applies to. */
const APPLICABILITY = "synthetic-web-front-end";

/** Publisher the flow records. */
const PUBLISHER = "Synthetic Publisher";

/** The pasted note the tests preview. */
const NOTE_TEXT = "The synthetic note explains the fixture front end.";

/** The edited note the tests preview a second time. */
const EDITED_TEXT = "The synthetic note explains the fixture front end, with one correction.";

/** The public page the URL entry point is given. */
const PUBLIC_URL = "https://example.test/docs/synthetic";

/** Display title the PDF entry point records. */
const PDF_TITLE = "Synthetic PDF document";

/** Private upload locator the PDF entry point records. */
const PDF_LOCATOR = "upload:synthetic-document";

/** The text the synthetic PDF parser extracts. */
const PDF_TEXT = "The synthetic PDF explains the fixture front end in one parsed paragraph.";

/** Canonical locator the acquisition port publishes for that page. */
const PUBLIC_LOCATOR = "https://example.test/docs/synthetic";

/** Path of the journey's notebook read. */
const NOTEBOOK_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/notebook`;

/** Path of the pasted-note preview route. */
const TEXT_PREVIEW_PATH = `${NOTEBOOK_PATH}/sources/preview/text`;

/** Path of the URL preview route. */
const URL_PREVIEW_PATH = `${NOTEBOOK_PATH}/sources/preview/url`;

/** Path of the confirmation route. */
const CONFIRM_PATH = `${NOTEBOOK_PATH}/sources`;

/** Path of the PDF preview route, whose metadata travels in the query. */
const PDF_PREVIEW_PATH = `${NOTEBOOK_PATH}/sources/preview/pdf`;

/** Path of the notebook selection revision. */
const SELECTION_PATH = `${NOTEBOOK_PATH}/selection`;

/** The requests each stubbed route received, so a test can prove what the flow sent. */
type Recorder = {
  /** Shared notebook reads, including the one a committed change repeats. */
  readonly reads: StubbedRequest[];
  /** Pasted-note previews, including every edit. */
  readonly textPreviews: StubbedRequest[];
  /** URL previews, including every explicit retry. */
  readonly urlPreviews: StubbedRequest[];
  /** PDF previews, with the document bytes the flow sent. */
  readonly pdfPreviews: StubbedRequest[];
  /** Confirmation attempts, including every retry of one preview. */
  readonly confirmations: StubbedRequest[];
  /** Notebook selection revisions. */
  readonly selections: StubbedRequest[];
};

/** Answers a test replaces, one per stubbed route. */
type Answers = {
  /** Response for a notebook read; the happy path when omitted. */
  readonly notebook?: ApiStub["respond"];
  /** Response for a pasted-note preview; the happy path when omitted. */
  readonly textPreview?: ApiStub["respond"];
  /** Response for a URL preview; the happy path when omitted. */
  readonly urlPreview?: ApiStub["respond"];
  /** Response for a PDF preview; the happy path when omitted. */
  readonly pdfPreview?: ApiStub["respond"];
  /** Response for a confirmation; the happy path when omitted. */
  readonly confirm?: ApiStub["respond"];
  /** Response for a selection revision; the committed happy path when omitted. */
  readonly selection?: ApiStub["respond"];
};

/** A promise whose settling a test controls, so a pending request can be observed. */
type Deferred<T> = {
  /** Value the stubbed route returns once the test settles it. */
  readonly promise: Promise<T>;
  /** Resolves the promise with the given value. */
  settle(value: T): void;
};

/**
 * Builds a promise a test settles by hand.
 * @returns The promise and the function that resolves it.
 */
function createDeferred<T>(): Deferred<T> {
  let settle: ((value: T) => void) | null = null;
  const promise = new Promise<T>((resolvePromise) => {
    settle = resolvePromise;
  });
  return {
    promise,
    settle: (value: T): void => {
      if (settle === null) {
        throw new Error("the deferred was never given a resolver");
      }
      settle(value);
    },
  };
}

/**
 * Normalises whitespace so an assertion about a sentence is not about its wrapping.
 * @param text Text to normalise, possibly absent.
 * @returns The text with runs of whitespace collapsed and the ends trimmed.
 */
function normalised(text: string | null | undefined): string {
  return (text ?? "").replace(/\s+/g, " ").trim();
}

/**
 * Reads one named region of the rendered flow as one string.
 * @param name Accessible name of the region, from its heading.
 * @returns The normalised text of the region.
 */
function regionText(name: string): string {
  return normalised(screen.getByRole("region", { name }).textContent);
}

/**
 * Reports whether a control is disabled.
 * @param element Control the test looked up by its role or label.
 * @returns True when the control is disabled.
 */
function isDisabled(element: HTMLElement): boolean {
  if (
    element instanceof HTMLInputElement ||
    element instanceof HTMLTextAreaElement ||
    element instanceof HTMLButtonElement
  ) {
    return element.disabled;
  }
  return false;
}

/**
 * Reports whether a radio control is checked.
 * @param element Control the test looked up by its role.
 * @returns True when the control is checked.
 */
function isChecked(element: HTMLElement): boolean {
  return element instanceof HTMLInputElement && element.checked;
}

/**
 * Reads the value of one labelled text control.
 * @param element Control the test looked up by its label.
 * @returns The control's current value.
 */
function controlValue(element: HTMLElement): string {
  if (element instanceof HTMLInputElement || element instanceof HTMLTextAreaElement) {
    return element.value;
  }
  throw new Error("the labelled control does not carry a value");
}

/**
 * Returns one recorded request, refusing an absent position in the recorder.
 * @param request Request the recorder holds at that position, possibly absent.
 * @param label Name of the request kind, for the failure message.
 * @returns The recorded request.
 */
function recorded(request: StubbedRequest | undefined, label: string): StubbedRequest {
  if (request === undefined) {
    throw new Error(`the test recorded no ${label}`);
  }
  return request;
}

/**
 * Builds one snapshot with the members the flow reads.
 * @param overrides Members to replace in the synthetic default.
 * @returns The snapshot document.
 */
function snapshot(overrides: Partial<SourceSnapshot> = {}): SourceSnapshot {
  return {
    schema_version: 1,
    id: EXISTING_SOURCE_ID,
    version: 1,
    kind: "documentation",
    title: "Synthetic documentation page",
    publisher: PUBLISHER,
    locator: PUBLIC_URL,
    access_state: "available",
    reuse_policy: "permitted",
    extraction_status: "extracted",
    content_hash: HASH_ONE,
    fetched_at: "2026-12-01T09:00:00Z",
    applicability: APPLICABILITY,
    visibility: "shared",
    ...overrides,
  };
}

/**
 * Builds one notebook source view.
 * @param overrides Members to replace in the synthetic default.
 * @returns The source view the notebook read publishes.
 */
function notebookSource(overrides: Partial<NotebookSource> = {}): NotebookSource {
  return {
    schema_version: 1,
    available: true,
    excluded: false,
    selected: true,
    snapshot: snapshot(),
    ...overrides,
  };
}

/**
 * Builds the notebook document the read route publishes.
 * @param options Version, listed sources and the stored selection lists.
 * @returns The notebook document.
 */
function notebookDocument(
  options: {
    readonly version?: number;
    readonly sources?: readonly NotebookSource[];
    readonly selected?: readonly string[];
    readonly excluded?: readonly string[];
  } = {},
): NotebookDocument {
  const notebook: LearningNotebook = {
    schema_version: 1,
    journey_id: JOURNEY_ID,
    plan_id: PLAN_ID,
    plan_version: 2,
    selected_snapshot_ids: [...(options.selected ?? [EXISTING_SOURCE_ID])],
    excluded_snapshot_ids: [...(options.excluded ?? [])],
    active_packs: [],
    note_ids: [],
  };
  return {
    schema_version: 1,
    notebook,
    version: options.version ?? NOTEBOOK_VERSION,
    sources: [...(options.sources ?? [notebookSource()])],
  };
}

/**
 * Builds one preview document the server would return.
 * @param overrides Members to replace in the synthetic pasted-note default.
 * @returns The preview document.
 */
function pdfPreviewDocument(): NotebookPreview {
  return previewDocument({
    preview_id: PREVIEW_ID_TWO,
    material: "pdf",
    text: PDF_TEXT,
    content_hash: HASH_TWO,
    locator: PDF_LOCATOR,
    title: PDF_TITLE,
    pages: [{ schema_version: 1, page_number: 1, start: 0, end: PDF_TEXT.length }],
    page_count: 2,
    parser: "pypdf 7.2.0",
  });
}

/**
 * Builds one preview document the server would return.
 * @param overrides Members to replace in the synthetic pasted-note default.
 * @returns The preview document.
 */
function previewDocument(overrides: Partial<NotebookPreview> = {}): NotebookPreview {
  return {
    schema_version: 1,
    preview_id: PREVIEW_ID_ONE,
    material: "text",
    text: NOTE_TEXT,
    content_hash: HASH_ONE,
    locator: NOTE_LOCATOR,
    title: NOTE_TITLE,
    applicability: APPLICABILITY,
    publisher: PUBLISHER,
    pages: [],
    page_count: null,
    parser: null,
    captured_at: null,
    ...overrides,
  };
}

/**
 * Builds one committed private-source receipt.
 * @param overrides Members to replace in the synthetic default.
 * @returns The receipt document.
 */
function sourceReceipt(overrides: Partial<NotebookSourceReceipt> = {}): NotebookSourceReceipt {
  return {
    schema_version: 1,
    source_id: CONFIRMED_SOURCE_ID,
    version: 1,
    kind: "notebook_upload",
    title: NOTE_TITLE,
    locator: NOTE_LOCATOR,
    applicability: APPLICABILITY,
    content_hash: HASH_ONE,
    byte_count: NOTE_TEXT.length,
    created_at: "2026-12-02T09:00:00Z",
    replayed: false,
    preview_id: PREVIEW_ID_ONE,
    visibility: "journey_private",
    policy_version: "notebook-source/1",
    lineage: {
      schema_version: 1,
      preview_content_hash: HASH_ONE,
      edited: false,
      page_locators_retained: false,
    },
    index: {
      schema_version: 1,
      source_count: 1,
      written: 1,
      updated: 0,
      unchanged: 0,
      removed: 0,
      expected_digest: "c".repeat(64),
      stored_digest: "c".repeat(64),
      current: true,
    },
    ...overrides,
  };
}

/**
 * Builds the committed revision the selection route publishes.
 * @param options Versions and the stored selection the revision produced.
 * @returns The committed selection result.
 */
function committedSelection(
  options: {
    readonly previousVersion?: number | null;
    readonly version?: number;
    readonly selected?: readonly string[];
    readonly excluded?: readonly string[];
  } = {},
): NotebookSelectionResult {
  const version = options.version ?? NOTEBOOK_VERSION + 1;
  const selected = [...(options.selected ?? [EXISTING_SOURCE_ID])];
  const excluded = [...(options.excluded ?? [])];
  return {
    schema_version: 1,
    version,
    notebook: {
      schema_version: 1,
      journey_id: JOURNEY_ID,
      plan_id: PLAN_ID,
      plan_version: 2,
      selected_snapshot_ids: selected,
      excluded_snapshot_ids: excluded,
      active_packs: [],
      note_ids: [],
    },
    revision: {
      schema_version: 1,
      journey_id: JOURNEY_ID,
      plan_id: PLAN_ID,
      plan_version: 2,
      notebook_version: version,
      previous_version: options.previousVersion ?? NOTEBOOK_VERSION,
      reason: "Synthetic learner reason.",
      selected_snapshot_ids: selected,
      excluded_snapshot_ids: excluded,
      active_packs: [],
    },
  };
}

/**
 * Wraps one payload in the success envelope the routes answer with.
 * @param result Payload the route publishes.
 * @returns A `200` response carrying that payload.
 */
function ok(result: unknown): Response {
  return jsonResponse(200, successBody(result));
}

/**
 * Wraps one payload in the success envelope, at the confirmation route's `201`.
 * @param result Payload the route publishes.
 * @returns A `201` response carrying that payload.
 */
function created(result: unknown): Response {
  return jsonResponse(201, successBody(result));
}

/**
 * Installs one in-memory private-source server as the flow's fetch implementation.
 *
 * The shared stub table answers every route by method and path; only the selection revision needs
 * its own branch because the table documents no `PUT` member and that helper belongs to W.02. An
 * unmatched request rejects like a dropped connection, so a flow that asks for a route the test
 * did not describe shows its failure state instead of receiving another route's answer.
 * @param answers Responses to use instead of the happy-path ones.
 * @returns The requests the flow sent, for the test's assertions.
 */
function serve(answers: Answers = {}): Recorder {
  const recorder: Recorder = {
    reads: [],
    textPreviews: [],
    urlPreviews: [],
    pdfPreviews: [],
    confirmations: [],
    selections: [],
  };
  const stubs: ApiStub[] = [
    {
      path: NOTEBOOK_PATH,
      respond: (request) => {
        recorder.reads.push(request);
        return (answers.notebook ?? (() => ok(notebookDocument())))(request);
      },
    },
    {
      path: TEXT_PREVIEW_PATH,
      method: "POST",
      respond: (request) => {
        recorder.textPreviews.push(request);
        return (answers.textPreview ?? (() => ok(previewDocument())))(request);
      },
    },
    {
      path: URL_PREVIEW_PATH,
      method: "POST",
      respond: (request) => {
        recorder.urlPreviews.push(request);
        return (
          answers.urlPreview ??
          (() =>
            ok(
              previewDocument({
                material: "url",
                locator: PUBLIC_LOCATOR,
                text: NOTE_TEXT,
                captured_at: "2026-12-01T09:00:00Z",
              }),
            ))
        )(request);
      },
    },
    {
      path: CONFIRM_PATH,
      method: "POST",
      respond: (request) => {
        recorder.confirmations.push(request);
        return (answers.confirm ?? (() => created(sourceReceipt())))(request);
      },
    },
  ];
  const table = stubFetch(stubs);
  vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    // The PDF preview's metadata lives in the query string, so its URL cannot be matched by an
    // exact path; the wrapper records it and lets the test answer it by its own branch.
    if (url.startsWith(`${PDF_PREVIEW_PATH}?`) && (init?.method ?? "GET").toUpperCase() === "POST") {
      const raw = init?.body;
      const request: StubbedRequest = {
        url,
        method: "POST",
        body: raw,
        headers: new Headers(init?.headers),
      };
      recorder.pdfPreviews.push(request);
      return Promise.resolve((answers.pdfPreview ?? (() => ok(pdfPreviewDocument())))(request));
    }
    if (url !== SELECTION_PATH || (init?.method ?? "GET").toUpperCase() !== "PUT") {
      return table(input, init);
    }
    const raw = init?.body;
    const request: StubbedRequest = {
      url,
      method: "PUT",
      body: typeof raw === "string" ? (JSON.parse(raw) as unknown) : undefined,
      headers: new Headers(init?.headers),
    };
    recorder.selections.push(request);
    return Promise.resolve(
      (answers.selection ?? (() => ok(committedSelection())))(request),
    );
  });
  return recorder;
}

/**
 * Mounts the flow with the shared synthetic session.
 * @param options Session to present, or null to render the missing-session state.
 */
function renderUpload(options: { readonly session?: SessionView | null } = {}): void {
  const session = options.session === undefined ? SESSION_VIEW : options.session;
  render(
    <AppProviders>
      <SourceUpload journeyId={JOURNEY_ID} session={session} />
    </AppProviders>,
  );
}

/**
 * Mounts the flow and the W.02 sources panel in one provider, so both share one notebook read.
 */
function renderWithPanel(): void {
  render(
    <AppProviders>
      <SourceUpload journeyId={JOURNEY_ID} session={SESSION_VIEW} />
      <SourcesPanel
        activityId={ACTIVITY_ID}
        journeyId={JOURNEY_ID}
        objectiveId={OBJECTIVE_ID}
        session={SESSION_VIEW}
      />
    </AppProviders>,
  );
}

/**
 * Fills the pasted-note form with the synthetic source.
 * @param text Note text to type, the unedited default when omitted.
 */
function fillNote(text: string = NOTE_TEXT): void {
  fireEvent.change(screen.getByLabelText("Title"), { target: { value: NOTE_TITLE } });
  fireEvent.change(screen.getByLabelText("Private locator"), {
    target: { value: NOTE_LOCATOR },
  });
  fireEvent.change(screen.getByLabelText("Applies to"), { target: { value: APPLICABILITY } });
  fireEvent.change(screen.getByLabelText("Publisher (optional)"), {
    target: { value: PUBLISHER },
  });
  fireEvent.change(screen.getByLabelText("Note text"), { target: { value: text } });
}

/**
 * Fills the PDF form with the synthetic document and returns the bytes the flow would send.
 * @returns The synthetic document, so a test can assert the body it carried.
 */
function fillPdf(): File {
  fireEvent.click(screen.getByRole("radio", { name: "A PDF I upload" }));
  const file = new File(["%PDF-1.7 synthetic bytes"], PDF_TITLE, { type: "application/pdf" });
  fireEvent.change(screen.getByLabelText("Title"), { target: { value: PDF_TITLE } });
  fireEvent.change(screen.getByLabelText("Private locator"), {
    target: { value: PDF_LOCATOR },
  });
  fireEvent.change(screen.getByLabelText("Applies to"), { target: { value: APPLICABILITY } });
  fireEvent.change(screen.getByLabelText("Publisher (optional)"), {
    target: { value: PUBLISHER },
  });
  fireEvent.change(screen.getByLabelText("PDF document"), { target: { files: [file] } });
  return file;
}

/**
 * Fills the public-page form with the synthetic source.
 */
function fillPublicPage(): void {
  fireEvent.change(screen.getByLabelText("Title"), { target: { value: NOTE_TITLE } });
  fireEvent.change(screen.getByLabelText("Page address"), { target: { value: PUBLIC_URL } });
  fireEvent.change(screen.getByLabelText("Applies to"), { target: { value: APPLICABILITY } });
  fireEvent.change(screen.getByLabelText("Publisher (optional)"), {
    target: { value: PUBLISHER },
  });
}

/**
 * Waits until the shared notebook read has answered and its pending state has cleared.
 * @param recorder The requests the test's server received.
 * @returns A promise that resolves when the read is no longer pending.
 */
async function waitForNotebook(recorder: Recorder): Promise<void> {
  await waitFor(() => {
    expect(recorder.reads.length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText("Loading the notebook selection")).toBeNull();
    expect(screen.queryByText("Re-reading the notebook after the committed revision.")).toBeNull();
  });
}

/**
 * Previews the synthetic pasted note and waits for the editor.
 * @param recorder The requests the test's server received.
 * @param text Note text to type before previewing.
 */
async function previewNote(recorder: Recorder, text: string = NOTE_TEXT): Promise<void> {
  await waitForNotebook(recorder);
  fillNote(text);
  fireEvent.click(screen.getByRole("button", { name: "Preview the note" }));
  await screen.findByLabelText("Text to store");
}

/**
 * Confirms the fresh preview and waits for the committed receipt.
 * @param recorder The requests the test's server received.
 */
async function confirmPreview(recorder: Recorder): Promise<void> {
  fireEvent.click(screen.getByRole("button", { name: "Confirm and store this source" }));
  await screen.findByText(`${CONFIRMED_SOURCE_ID} at version 1`);
  await waitFor(() => {
    expect(recorder.reads.length).toBeGreaterThanOrEqual(2);
  });
  await waitForNotebook(recorder);
}

/**
 * Reads the selection lists and expected version from one `PUT` request.
 * @param request The recorded selection request.
 * @returns The two identifier lists and the version the revision asserted.
 */
function selectionBody(request: StubbedRequest): {
  readonly selected: readonly string[];
  readonly excluded: readonly string[];
  readonly expectedVersion: number;
} {
  const body: unknown = request.body;
  if (typeof body !== "object" || body === null || Array.isArray(body)) {
    throw new Error("the selection request carried no JSON object");
  }
  const document = body as Record<string, unknown>;
  const selected = document.selected_snapshot_ids;
  const excluded = document.excluded_snapshot_ids;
  const expectedVersion = document.expected_notebook_version;
  if (
    !Array.isArray(selected) ||
    !Array.isArray(excluded) ||
    typeof expectedVersion !== "number"
  ) {
    throw new Error("the selection request did not carry the lists this revision names");
  }
  return { selected: [...selected], excluded: [...excluded], expectedVersion };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("SourceUpload entry points", () => {
  it("renders one flow heading and the three labelled entry points the contract publishes", async () => {
    const recorder = serve();
    renderUpload();
    await waitForNotebook(recorder);

    // One top-level heading names the flow; every input is reached by its visible label.
    expect(
      screen.getByRole("heading", { level: 2, name: "Add a private source" }),
    ).not.toBeNull();
    expect(screen.getByLabelText("Title")).not.toBeNull();
    expect(screen.getByLabelText("Private locator")).not.toBeNull();
    expect(screen.getByLabelText("Applies to")).not.toBeNull();
    expect(screen.getByLabelText("Publisher (optional)")).not.toBeNull();
    expect(screen.getByLabelText("Note text")).not.toBeNull();

    // The three entry points are native radios; each replaces only the fields its own route takes.
    expect(screen.getByRole("radio", { name: "A note I paste" })).not.toBeNull();
    expect(screen.getByRole("radio", { name: "A public page address" })).not.toBeNull();
    expect(screen.getByRole("radio", { name: "A PDF I upload" })).not.toBeNull();
    const pdfRadio = screen.getByRole("radio", { name: "A PDF I upload" });
    expect(pdfRadio.getAttribute("aria-disabled")).toBeNull();

    fireEvent.click(pdfRadio);
    expect(screen.getByLabelText("PDF document")).not.toBeNull();
    expect(screen.getByLabelText("Private locator")).not.toBeNull();
    expect(screen.getByRole("button", { name: "Preview the PDF" })).not.toBeNull();

    fireEvent.click(screen.getByRole("radio", { name: "A public page address" }));
    expect(screen.getByLabelText("Page address")).not.toBeNull();
    expect(screen.queryByLabelText("Private locator")).toBeNull();
    fireEvent.click(screen.getByRole("radio", { name: "A note I paste" }));
    expect(screen.getByLabelText("Private locator")).not.toBeNull();

    expect(recorder.confirmations).toHaveLength(0);
  });

  it("previews a PDF as application/pdf with its metadata in the published query", async () => {
    const recorder = serve();
    renderUpload();
    await waitForNotebook(recorder);

    const file = fillPdf();
    fireEvent.click(screen.getByRole("button", { name: "Preview the PDF" }));
    await screen.findByLabelText("Text to store");
    expect(recorder.pdfPreviews).toHaveLength(1);

    // The four documented members travel in the query and the document bytes are the body.
    const request = recorded(recorder.pdfPreviews[0], "PDF preview");
    const url = new URL(request.url, "https://roleward.test");
    expect(url.pathname).toBe(PDF_PREVIEW_PATH);
    expect(url.searchParams.get("locator")).toBe(PDF_LOCATOR);
    expect(url.searchParams.get("title")).toBe(PDF_TITLE);
    expect(url.searchParams.get("applicability")).toBe(APPLICABILITY);
    expect(url.searchParams.get("publisher")).toBe(PUBLISHER);
    expect(request.headers.get("Content-Type")).toBe("application/pdf");
    expect(request.body).toBe(file);

    // The parsed preview states its material, page count and parser, and the editor holds its text.
    const previewRegion = regionText("Preview");
    expect(previewRegion).toContain("pdf");
    expect(previewRegion).toContain("2 pages were parsed");
    expect(previewRegion).toContain("pypdf 7.2.0");
    expect(controlValue(screen.getByLabelText("Text to store"))).toBe(PDF_TEXT);

    // A document is confirmed only through the preview the learner saw.
    fireEvent.click(screen.getByRole("button", { name: "Confirm and store this source" }));
    await waitFor(() => expect(recorder.confirmations).toHaveLength(1));
    expect(recorder.confirmations[0]?.body).toMatchObject({
      preview_id: PREVIEW_ID_TWO,
      content_hash: HASH_TWO,
    });
    expect(recorder.confirmations[0]?.body).not.toHaveProperty("text");
  });

  it("keeps the paste fallback and the metadata when a PDF is refused", async () => {
    const recorder = serve({
      pdfPreview: () =>
        jsonResponse(
          503,
          failureBody("SOURCE_UNAVAILABLE", "The PDF extraction port refused this document."),
        ),
    });
    renderUpload();
    await waitForNotebook(recorder);

    fillPdf();
    fireEvent.click(screen.getByRole("button", { name: "Preview the PDF" }));
    const previewRegion = screen.getByRole("region", { name: "Preview" });
    const alert = await within(previewRegion).findByRole("alert");
    const text = normalised(alert.textContent);
    expect(text).toContain("SOURCE_UNAVAILABLE");
    expect(text).toContain("The PDF extraction port refused this document.");
    expect(screen.queryByLabelText("Text to store")).toBeNull();
    expect(recorder.confirmations).toHaveLength(0);

    // The fallback switches to the note entry point and loses nothing the learner typed.
    fireEvent.click(screen.getByRole("button", { name: "Paste the text instead" }));
    expect(isChecked(screen.getByRole("radio", { name: "A note I paste" }))).toBe(true);
    expect(controlValue(screen.getByLabelText("Title"))).toBe(PDF_TITLE);
    expect(controlValue(screen.getByLabelText("Private locator"))).toBe(PDF_LOCATOR);
    expect(controlValue(screen.getByLabelText("Applies to"))).toBe(APPLICABILITY);
    expect(controlValue(screen.getByLabelText("Publisher (optional)"))).toBe(PUBLISHER);
    expect(screen.queryByRole("button", { name: "Confirm and store this source" })).toBeNull();
    expect(recorder.textPreviews).toHaveLength(0);
  });

  it("states that no source can be added without a session and reads nothing", async () => {
    const recorder = serve();
    renderUpload({ session: null });

    expect(
      screen.getByRole("heading", { level: 2, name: "Add a private source" }),
    ).not.toBeNull();
    expect(screen.getByRole("status").textContent).toContain("No session is presented");
    expect(screen.queryByLabelText("Title")).toBeNull();
    expect(recorder.reads).toHaveLength(0);
    expect(recorder.textPreviews).toHaveLength(0);
  });
});

describe("SourceUpload preview and confirmation", () => {
  it("previews a pasted note without storing it and states exactly what a confirmation would commit", async () => {
    const recorder = serve();
    renderUpload();
    await previewNote(recorder);

    expect(recorder.textPreviews).toHaveLength(1);
    expect(recorder.textPreviews[0]?.body).toMatchObject({
      schema_version: 1,
      text: NOTE_TEXT,
      title: NOTE_TITLE,
      locator: NOTE_LOCATOR,
      applicability: APPLICABILITY,
      publisher: PUBLISHER,
    });
    expect(recorder.textPreviews[0]?.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(recorder.confirmations).toHaveLength(0);

    const preview = screen.getByRole("region", { name: "Preview" });
    expect(normalised(preview.textContent)).toContain(NOTE_TITLE);
    expect(normalised(preview.textContent)).toContain(NOTE_LOCATOR);
    expect(normalised(preview.textContent)).toContain(PUBLISHER);
    expect(normalised(preview.textContent)).toContain(APPLICABILITY);
    expect(normalised(preview.textContent)).toContain(PREVIEW_ID_ONE);
    expect(normalised(preview.textContent)).toContain(HASH_ONE);

    // The confirmation is a separate, labelled action that names every fact being committed and
    // the journey-private scope; it is available only because the editor still holds the preview.
    const confirm = screen.getByRole("region", { name: "Confirm this source" });
    const confirmText = normalised(confirm.textContent);
    expect(confirmText).toContain(NOTE_TITLE);
    expect(confirmText).toContain(NOTE_LOCATOR);
    expect(confirmText).toContain(PUBLISHER);
    expect(confirmText).toContain(APPLICABILITY);
    expect(confirmText).toContain("journey_private");
    expect(confirmText).toContain("a source only this journey may read");
    expect(isDisabled(screen.getByRole("button", { name: "Confirm and store this source" }))).toBe(
      false,
    );
  });

  it("sends an edited preview through the text route again and confirms only the new handle", async () => {
    const recorder = serve({
      textPreview: (request) => {
        const body: unknown = request.body;
        const edited =
          typeof body === "object" &&
          body !== null &&
          (body as Record<string, unknown>).text === EDITED_TEXT;
        return ok(
          edited
            ? previewDocument({ preview_id: PREVIEW_ID_TWO, content_hash: HASH_TWO, text: EDITED_TEXT })
            : previewDocument(),
        );
      },
    });
    renderUpload();
    await previewNote(recorder);

    // An edit does not change the preview; the confirmation waits for a second preview.
    fireEvent.change(screen.getByLabelText("Text to store"), {
      target: { value: EDITED_TEXT },
    });
    expect(isDisabled(screen.getByRole("button", { name: "Confirm and store this source" }))).toBe(
      true,
    );
    expect(regionText("Preview")).toContain("The text was edited after the last preview");

    fireEvent.click(screen.getByRole("button", { name: "Preview the edited text" }));
    await waitFor(() => {
      expect(recorder.textPreviews).toHaveLength(2);
    });
    expect(recorder.textPreviews[1]?.body).toMatchObject({
      text: EDITED_TEXT,
      title: NOTE_TITLE,
      locator: NOTE_LOCATOR,
      applicability: APPLICABILITY,
      publisher: PUBLISHER,
    });
    await waitFor(() => {
      expect(controlValue(screen.getByLabelText("Text to store"))).toBe(
        EDITED_TEXT,
      );
    });
    expect(regionText("Preview")).toContain(PREVIEW_ID_TWO);
    expect(regionText("Preview")).toContain(HASH_TWO);
    expect(isDisabled(screen.getByRole("button", { name: "Confirm and store this source" }))).toBe(
      false,
    );

    fireEvent.click(screen.getByRole("button", { name: "Confirm and store this source" }));
    await screen.findByText(`${CONFIRMED_SOURCE_ID} at version 1`);
    expect(recorder.confirmations).toHaveLength(1);
    expect(recorder.confirmations[0]?.body).toMatchObject({
      schema_version: 1,
      preview_id: PREVIEW_ID_TWO,
      content_hash: HASH_TWO,
    });
    expect(recorder.confirmations[0]?.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(recorder.confirmations[0]?.headers.get("Idempotency-Key")).not.toBeNull();
  });

  it("previews and confirms a permitted public page through the acquisition port", async () => {
    const recorder = serve({
      confirm: () => created(sourceReceipt({ locator: PUBLIC_LOCATOR })),
    });
    renderUpload();
    await waitForNotebook(recorder);
    fireEvent.click(screen.getByRole("radio", { name: "A public page address" }));
    fillPublicPage();
    fireEvent.click(screen.getByRole("button", { name: "Preview the page" }));
    await screen.findByLabelText("Text to store");

    expect(recorder.urlPreviews).toHaveLength(1);
    expect(recorder.urlPreviews[0]?.body).toMatchObject({
      schema_version: 1,
      url: PUBLIC_URL,
      title: NOTE_TITLE,
      applicability: APPLICABILITY,
      publisher: PUBLISHER,
    });
    expect(regionText("Preview")).toContain(PUBLIC_LOCATOR);
    expect(regionText("Preview")).toContain("2026-12-01T09:00:00Z");
    expect(regionText("Preview")).toContain("url");

    fireEvent.click(screen.getByRole("button", { name: "Confirm and store this source" }));
    await screen.findByText(`${CONFIRMED_SOURCE_ID} at version 1`);
    expect(recorder.confirmations[0]?.body).toMatchObject({
      preview_id: PREVIEW_ID_ONE,
      content_hash: HASH_ONE,
    });
    expect(regionText("Stored source")).toContain(PUBLIC_LOCATOR);
  });

  it("announces a pending confirmation and shows the receipt's journey-private label without the text", async () => {
    const pending = createDeferred<Response>();
    const recorder = serve({ confirm: () => pending.promise });
    renderUpload();
    await previewNote(recorder);
    fireEvent.click(screen.getByRole("button", { name: "Confirm and store this source" }));

    // The pending state is announced while the request is unanswered.
    expect(screen.getByRole("status").textContent).toContain(
      "Confirming the preview and storing the private source.",
    );
    pending.settle(created(sourceReceipt()));

    const stored = screen.getByRole("region", { name: "Stored source" });
    await waitFor(() => {
      expect(normalised(stored.textContent)).toContain("journey_private");
    });
    const text = normalised(stored.textContent);
    expect(text).toContain("a source only this journey may read");
    expect(text).toContain("notebook_upload");
    expect(text).toContain(NOTE_TITLE);
    expect(text).toContain(NOTE_LOCATOR);
    expect(text).toContain("no — this receipt is the first commit");
    expect(text).toContain("current: yes");
    // The receipt carries no text, and the committed preview is no longer on screen.
    expect(text).not.toContain(NOTE_TEXT);
    expect(screen.queryByLabelText("Text to store")).toBeNull();
    expect(text).toContain("no delete route");
    expect(recorder.confirmations).toHaveLength(1);
  });
});

describe("SourceUpload refusals", () => {
  it("shows the acquisition port's typed refusal for a locator it refused and offers the paste fallback", async () => {
    const recorder = serve({
      urlPreview: () =>
        jsonResponse(
          503,
          failureBody("SOURCE_UNAVAILABLE", "The acquisition port refused this locator.", {
            retryable: true,
          }),
        ),
    });
    renderUpload();
    await waitForNotebook(recorder);
    fireEvent.click(screen.getByRole("radio", { name: "A public page address" }));
    fillPublicPage();
    fireEvent.click(screen.getByRole("button", { name: "Preview the page" }));

    const preview = screen.getByRole("region", { name: "Preview" });
    const alert = await within(preview).findByRole("alert");
    const text = normalised(alert.textContent);
    expect(text).toContain("SOURCE_UNAVAILABLE");
    expect(text).toContain("The acquisition port refused this locator.");
    expect(text).toContain("The server reported that the same request may succeed later.");
    expect(recorder.confirmations).toHaveLength(0);
    expect(regionText("Stored source")).toContain("No source has been confirmed");

    // The paste fallback is offered and keeps every value the learner typed.
    fireEvent.click(within(preview).getByRole("button", { name: "Paste a note instead" }));
    expect(screen.getByLabelText("Private locator")).not.toBeNull();
    expect(controlValue(screen.getByLabelText("Title"))).toBe(NOTE_TITLE);
    expect(controlValue(screen.getByLabelText("Applies to"))).toBe(APPLICABILITY);
  });

  it("shows the server's published refusal code for a malformed pasted value and stores nothing", async () => {
    const recorder = serve({
      textPreview: () =>
        jsonResponse(
          422,
          failureBody("INVALID_DOCUMENT", "The pasted text is empty or over the input ceiling."),
        ),
    });
    renderUpload();
    await waitForNotebook(recorder);
    fillNote("");
    fireEvent.click(screen.getByRole("button", { name: "Preview the note" }));

    const alert = await screen.findByRole("alert");
    const text = normalised(alert.textContent);
    expect(text).toContain("INVALID_DOCUMENT");
    expect(text).toContain("The pasted text is empty or over the input ceiling.");
    expect(text).toContain("repeating this request unchanged will not succeed");
    expect(recorder.confirmations).toHaveLength(0);

    // The draft survives the refusal exactly as it was typed.
    expect(controlValue(screen.getByLabelText("Title"))).toBe(NOTE_TITLE);
    expect(controlValue(screen.getByLabelText("Private locator"))).toBe(NOTE_LOCATOR);
    expect(controlValue(screen.getByLabelText("Applies to"))).toBe(APPLICABILITY);
    expect(screen.queryByLabelText("Text to store")).toBeNull();
  });

  it("shows the payload code for a body the transport refused before it was read", async () => {
    const recorder = serve({
      textPreview: () =>
        jsonResponse(
          413,
          failureBody(
            "PAYLOAD_TOO_LARGE",
            "The preview request is larger than the 131072-byte body limit",
          ),
        ),
    });
    renderUpload();
    await waitForNotebook(recorder);
    fillNote();
    fireEvent.click(screen.getByRole("button", { name: "Preview the note" }));

    const alert = await screen.findByRole("alert");
    const text = normalised(alert.textContent);
    expect(text).toContain("PAYLOAD_TOO_LARGE");
    expect(text).toContain("The preview request is larger than the 131072-byte body limit");
    expect(recorder.confirmations).toHaveLength(0);
    expect(controlValue(screen.getByLabelText("Note text"))).toBe(NOTE_TEXT);
  });

  it("keeps the previous preview and the edited text when a second preview is refused", async () => {
    const recorder = serve({
      textPreview: (request) => {
        const body: unknown = request.body;
        const edited =
          typeof body === "object" &&
          body !== null &&
          (body as Record<string, unknown>).text === EDITED_TEXT;
        return edited
          ? jsonResponse(
              503,
              failureBody("SOURCE_UNAVAILABLE", "The source could not be read again.", {
                retryable: true,
              }),
            )
          : ok(previewDocument());
      },
    });
    renderUpload();
    await previewNote(recorder);
    fireEvent.change(screen.getByLabelText("Text to store"), {
      target: { value: EDITED_TEXT },
    });
    fireEvent.click(screen.getByRole("button", { name: "Preview the edited text" }));

    const preview = screen.getByRole("region", { name: "Preview" });
    const alert = await within(preview).findByRole("alert");
    expect(normalised(alert.textContent)).toContain("SOURCE_UNAVAILABLE");
    // The previous preview is still the one on screen, and the learner's edit is not discarded.
    expect(normalised(preview.textContent)).toContain(PREVIEW_ID_ONE);
    expect(normalised(preview.textContent)).toContain(HASH_ONE);
    expect(controlValue(screen.getByLabelText("Text to store"))).toBe(
      EDITED_TEXT,
    );
    expect(isDisabled(screen.getByRole("button", { name: "Confirm and store this source" }))).toBe(
      true,
    );
    expect(regionText("Confirm this source")).toContain(NOTE_TITLE);
    expect(recorder.confirmations).toHaveLength(0);
  });

  it("keeps the preview and the draft when a confirmation is refused", async () => {
    const recorder = serve({
      confirm: () =>
        jsonResponse(
          503,
          failureBody("SOURCE_UNAVAILABLE", "The source could not be stored.", { retryable: true }),
        ),
    });
    renderUpload();
    await previewNote(recorder);
    fireEvent.click(screen.getByRole("button", { name: "Confirm and store this source" }));

    const confirm = screen.getByRole("region", { name: "Confirm this source" });
    const alert = await within(confirm).findByRole("alert");
    expect(normalised(alert.textContent)).toContain("SOURCE_UNAVAILABLE");
    expect(normalised(alert.textContent)).toContain("The source could not be stored.");
    expect(normalised(screen.getByRole("region", { name: "Preview" }).textContent)).toContain(
      PREVIEW_ID_ONE,
    );
    expect(controlValue(screen.getByLabelText("Text to store"))).toBe(NOTE_TEXT);
    expect(isDisabled(screen.getByRole("button", { name: "Confirm and store this source" }))).toBe(
      false,
    );
    expect(regionText("Stored source")).toContain("No source has been confirmed");
    expect(recorder.confirmations).toHaveLength(1);
  });

  it("presents one idempotency key for a retried preview and a new key after the text changes", async () => {
    let attempts = 0;
    const recorder = serve({
      textPreview: (request) => {
        const body: unknown = request.body;
        const edited =
          typeof body === "object" &&
          body !== null &&
          (body as Record<string, unknown>).text === EDITED_TEXT;
        return ok(
          edited
            ? previewDocument({ preview_id: PREVIEW_ID_TWO, content_hash: HASH_TWO, text: EDITED_TEXT })
            : previewDocument(),
        );
      },
      confirm: () => {
        attempts += 1;
        return attempts <= 2
          ? jsonResponse(
              503,
              failureBody("SOURCE_UNAVAILABLE", "The source could not be stored.", {
                retryable: true,
              }),
            )
          : created(sourceReceipt());
      },
    });
    renderUpload();
    await previewNote(recorder);

    // Two attempts of the same unanswered commit present the same replay key.
    fireEvent.click(screen.getByRole("button", { name: "Confirm and store this source" }));
    await within(screen.getByRole("region", { name: "Confirm this source" })).findByRole("alert");
    fireEvent.click(screen.getByRole("button", { name: "Confirm and store this source" }));
    await waitFor(() => expect(recorder.confirmations).toHaveLength(2));
    const firstKey = recorder.confirmations[0]?.headers.get("Idempotency-Key") ?? null;
    const retryKey = recorder.confirmations[1]?.headers.get("Idempotency-Key") ?? null;
    expect(firstKey).not.toBeNull();
    expect(retryKey).toBe(firstKey);
    expect(recorder.confirmations[0]?.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(recorder.confirmations[1]?.body).toMatchObject({
      preview_id: PREVIEW_ID_ONE,
      content_hash: HASH_ONE,
    });

    // As soon as the preview changes, the new handle is a new logical request and mints a new key.
    await within(screen.getByRole("region", { name: "Confirm this source" })).findByRole("alert");
    fireEvent.change(screen.getByLabelText("Text to store"), {
      target: { value: EDITED_TEXT },
    });
    fireEvent.click(screen.getByRole("button", { name: "Preview the edited text" }));
    await waitFor(() => expect(recorder.textPreviews).toHaveLength(2));
    expect(regionText("Preview")).toContain(PREVIEW_ID_TWO);
    fireEvent.click(screen.getByRole("button", { name: "Confirm and store this source" }));
    await screen.findByText(`${CONFIRMED_SOURCE_ID} at version 1`);

    expect(recorder.confirmations).toHaveLength(3);
    expect(recorder.confirmations[2]?.body).toMatchObject({
      preview_id: PREVIEW_ID_TWO,
      content_hash: HASH_TWO,
    });
    const changedKey = recorder.confirmations[2]?.headers.get("Idempotency-Key") ?? null;
    expect(changedKey).not.toBeNull();
    expect(changedKey).not.toBe(firstKey);
  });
});

describe("SourceUpload selection after a commit", () => {
  it("includes the committed source at the read version, then excludes it through the same revision route", async () => {
    // One notebook document is updated by the selection stub, so the shared read follows the
    // committed versions exactly as the server would.
    let notebook = notebookDocument();
    const privateSource = notebookSource({
      snapshot: snapshot({
        id: CONFIRMED_SOURCE_ID,
        kind: "notebook_upload",
        title: NOTE_TITLE,
        publisher: PUBLISHER,
        locator: NOTE_LOCATOR,
        content_hash: HASH_ONE,
        fetched_at: "2026-12-02T09:00:00Z",
        applicability: APPLICABILITY,
        visibility: "journey_private",
      }),
    });
    const recorder = serve({
      notebook: () => ok(notebook),
      selection: (request) => {
        const body = selectionBody(request);
        const version = body.expectedVersion + 1;
        notebook = notebookDocument({
          version,
          // Every revision this test sends names the confirmed source in exactly one list, so the
          // read lists it with the stored choice and the next revision can see it.
          sources: [
            notebookSource(),
            notebookSource({
              selected: body.selected.includes(CONFIRMED_SOURCE_ID),
              excluded: body.excluded.includes(CONFIRMED_SOURCE_ID),
              snapshot: privateSource.snapshot,
            }),
          ],
          selected: body.selected,
          excluded: body.excluded,
        });
        return ok(
          committedSelection({
            previousVersion: body.expectedVersion,
            version,
            selected: body.selected,
            excluded: body.excluded,
          }),
        );
      },
    });
    renderUpload();
    await previewNote(recorder);
    await confirmPreview(recorder);

    // The read is re-reading the version the confirmation produced; the controls wait for it.
    const stored = screen.getByRole("region", { name: "Stored source" });
    await waitForNotebook(recorder);
    fireEvent.change(within(stored).getByLabelText("Why are you changing the selection?"), {
      target: { value: "I want this note in the notebook." },
    });
    expect(isDisabled(screen.getByRole("button", { name: "Include this source in the notebook" }))).toBe(
      false,
    );
    fireEvent.click(screen.getByRole("button", { name: "Include this source in the notebook" }));

    await waitFor(() => expect(recorder.selections).toHaveLength(1));
    const include = selectionBody(recorded(recorder.selections[0], "selection revision"));
    expect(include.expectedVersion).toBe(NOTEBOOK_VERSION);
    expect(include.selected).toEqual([EXISTING_SOURCE_ID, CONFIRMED_SOURCE_ID]);
    expect(include.excluded).toEqual([]);
    expect(recorder.selections[0]?.body).toMatchObject({
      plan_id: PLAN_ID,
      plan_version: 2,
      reason: "I want this note in the notebook.",
      expected_notebook_version: NOTEBOOK_VERSION,
    });

    await waitFor(() => {
      expect(regionText("Stored source")).toContain("The selection moved from notebook version 3");
    });
    await waitForNotebook(recorder);
    // The fresh read lists the source as selected, so the same control cannot re-commit it, and a
    // new reason is needed before the exclusion revision can be sent.
    expect(regionText("Stored source")).toContain("The notebook currently records this source as selected.");
    expect(isDisabled(screen.getByRole("button", { name: "Include this source in the notebook" }))).toBe(
      true,
    );

    // Exclusion is the only control after a commit; it names the fresh version and the new list.
    fireEvent.change(screen.getByLabelText("Why are you changing the selection?"), {
      target: { value: "I do not want the tutor to teach from it." },
    });
    expect(isDisabled(screen.getByRole("button", { name: "Exclude this source from the notebook" }))).toBe(
      false,
    );
    fireEvent.click(screen.getByRole("button", { name: "Exclude this source from the notebook" }));
    await waitFor(() => expect(recorder.selections).toHaveLength(2));
    const exclude = selectionBody(recorded(recorder.selections[1], "selection revision"));
    expect(exclude.expectedVersion).toBe(NOTEBOOK_VERSION + 1);
    expect(exclude.selected).toEqual([EXISTING_SOURCE_ID]);
    expect(exclude.excluded).toEqual([CONFIRMED_SOURCE_ID]);

    await waitFor(() => {
      expect(regionText("Stored source")).toContain("The selection moved from notebook version 4");
    });
    await waitForNotebook(recorder);
    // The stored source and its text never become a deletion claim.
    expect(regionText("Stored source")).toContain("no delete route for a committed source");
    expect(regionText("Stored source")).toContain("The notebook currently records this source as excluded.");
    expect(regionText("Stored source")).not.toContain("was deleted");
  });

  it("keeps the reason and the receipt on a stale revision and never re-sends until the notebook is reloaded", async () => {
    const reasonText = "I want this note in the notebook.";
    const recorder = serve({
      selection: () =>
        jsonResponse(
          409,
          failureBody("STALE_VERSION", "The notebook moved on from the version you read.", {
            details: { expected_version: NOTEBOOK_VERSION, actual_version: NOTEBOOK_VERSION + 1 },
          }),
        ),
    });
    renderUpload();
    await previewNote(recorder);
    await confirmPreview(recorder);

    const stored = screen.getByRole("region", { name: "Stored source" });
    fireEvent.change(within(stored).getByLabelText("Why are you changing the selection?"), {
      target: { value: reasonText },
    });
    fireEvent.click(screen.getByRole("button", { name: "Include this source in the notebook" }));
    const alert = await within(stored).findByRole("alert");
    const text = normalised(alert.textContent);
    expect(text).toContain("This selection asserted notebook version 3.");
    expect(text).toContain("The server holds notebook version 4.");

    // The reason and the receipt survive, and the stale state offers one explicit reload instead
    // of silently re-basing the revision.
    expect(controlValue(within(stored).getByLabelText("Why are you changing the selection?"))).toBe(
      reasonText,
    );
    expect(regionText("Stored source")).toContain(CONFIRMED_SOURCE_ID);
    expect(isDisabled(screen.getByRole("button", { name: "Include this source in the notebook" }))).toBe(
      true,
    );
    expect(recorder.selections).toHaveLength(1);

    fireEvent.click(within(stored).getByRole("button", { name: "Reload the notebook" }));
    await waitFor(() => expect(recorder.reads.length).toBeGreaterThanOrEqual(3));
    await waitFor(() => {
      expect(isDisabled(screen.getByRole("button", { name: "Include this source in the notebook" }))).toBe(
        false,
      );
    });
    expect(controlValue(within(stored).getByLabelText("Why are you changing the selection?"))).toBe(
      reasonText,
    );
    expect(recorder.selections).toHaveLength(1);
  });

  it("shows the committed source in the sources panel without exposing its text", async () => {
    let notebook = notebookDocument();
    const privateSource = notebookSource({
      snapshot: snapshot({
        id: CONFIRMED_SOURCE_ID,
        kind: "notebook_upload",
        title: NOTE_TITLE,
        publisher: PUBLISHER,
        locator: NOTE_LOCATOR,
        content_hash: HASH_ONE,
        fetched_at: "2026-12-02T09:00:00Z",
        applicability: APPLICABILITY,
        visibility: "journey_private",
      }),
    });
    const recorder = serve({
      notebook: () => ok(notebook),
      selection: (request) => {
        const body = selectionBody(request);
        const version = body.expectedVersion + 1;
        notebook = notebookDocument({
          version,
          sources: [notebookSource(), privateSource],
          selected: body.selected,
          excluded: body.excluded,
        });
        return ok(
          committedSelection({
            previousVersion: body.expectedVersion,
            version,
            selected: body.selected,
            excluded: body.excluded,
          }),
        );
      },
    });
    renderWithPanel();
    await waitForNotebook(recorder);
    // The panel and the upload flow share one read, so mounting both issues one notebook request.
    expect(recorder.reads).toHaveLength(1);

    await previewNote(recorder);
    await confirmPreview(recorder);
    const stored = screen.getByRole("region", { name: "Stored source" });
    await waitForNotebook(recorder);
    fireEvent.change(within(stored).getByLabelText("Why are you changing the selection?"), {
      target: { value: "I want this note in the notebook." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Include this source in the notebook" }));
    await waitFor(() => expect(recorder.selections).toHaveLength(1));
    await waitForNotebook(recorder);

    // The sources panel lists the source the upload flow confirmed, by metadata and scope only.
    const panel = screen.getByRole("region", { name: "Sources for this objective" });
    const group = within(panel).getByRole("group", { name: NOTE_TITLE });
    const groupText = normalised(group.textContent);
    expect(groupText).toContain("journey_private");
    expect(groupText).toContain("notebook_upload");
    expect(groupText).toContain("selected");
    expect(groupText).toContain("A journey-private source that only this journey can read.");
    expect(normalised(panel.textContent)).not.toContain(NOTE_TEXT);
  });
});
