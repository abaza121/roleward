import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { JSX } from "react";
import type {
  ExportRenderResult,
  ExportWarning,
  JourneyExport,
  PlanAppendixContent,
  PlanSection,
  PlanSectionContent,
  SourceManifestEntry,
} from "../../api/export";
import { PLAN_SECTIONS } from "../../api/export";
import { AppProviders } from "../../app/providers";
import { SessionProvider } from "../auth/SessionProvider";
import {
  failureBody,
  jsonResponse,
  JOURNEY_ID,
  SESSION_VIEW,
  sessionResponse,
  stubFetch,
} from "../../test/apiStubs";
import type { ApiStub, StubbedRequest } from "../../test/apiStubs";
import { ExportPage } from "./ExportPage";

/**
 * Page tests for the export view.
 *
 * Every value is synthetic: the plan, run, snapshot and locator identifiers are invented, the note
 * describes an invented plan version and no fixture names a real person, employer or source. The
 * stubs answer the session and export routes in the envelopes the contract publishes, so an
 * assertion is about the page's behaviour rather than about a hand-built document.
 *
 * The tests are the page's acceptance: the ready state led by the download and its plan version, with
 * the render's warnings and omissions readable before the note is previewed; the committed Markdown
 * then previewed through the sanitised pipeline inside a bounded, focusable region; the eight named
 * sections marked present or absent; every warning listed with its own code and message; the
 * metadata-only sources; the omissions the export makes for privacy; the download of the filed note
 * as UTF-8 under the unchanged server filename that the copy promises; the one replay key a retried
 * render reuses; and a separate announced state for each refusal.
 */

/** Session route the shell reads before the page may render anything. */
const SESSION_PATH = "/api/v1/auth/session";

/** Export route both operations answer; the method separates the render from the download. */
const EXPORT_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/export`;

/** Approved plan version the synthetic render filed. */
const PLAN_VERSION = 7;

/** Plan the synthetic export renders. */
const PLAN_ID = "plan:0190f3a0-0000-7000-8000-abcdefabcdef";

/** Operation run that rendered and filed the artefact. */
const RUN_ID = "run:0190f3a0-0000-7000-8000-abcdefabcdef";

/** SHA-256 the server computed from the Markdown; a synthetic 64-hex value. */
const CONTENT_HASH = "9f2c4d1e8b7a6053c4d2e10f9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d3e2f1a0b";

/** Snapshot the synthetic manifest cites as readable. */
const SNAPSHOT_AVAILABLE = "source:0190f3a0-1000-7000-8000-abcdefabcdef";

/** Snapshot the synthetic manifest cites as unreadable and metadata-only. */
const SNAPSHOT_PRIVATE = "source:0190f3a0-2000-7000-8000-abcdefabcdef";

/** Source pack that selected both snapshots. */
const PACK_ID = "pack:0190f3a0-3000-7000-8000-abcdefabcdef";

/** Objective the first snapshot was selected for. */
const OBJECTIVE_A = "objective:0190f3a0-4000-7000-8000-abcdefabcdef";

/** Objective the second snapshot was selected for. */
const OBJECTIVE_B = "objective:0190f3a0-5000-7000-8000-abcdefabcdef";

/** Path the download addresses: the filed plan version, which the render states in its body. */
const DOWNLOAD_PATH = `${EXPORT_PATH}?plan_version=${String(PLAN_VERSION)}`;

/** Filename the download response's attachment header carries, built from the plan version. */
const DOWNLOAD_FILENAME = `journey-export-plan-v${String(PLAN_VERSION)}.md`;

/** Accessible name of the download control, which names the version the file is served under. */
const DOWNLOAD_BUTTON_NAME = `Download the export note for plan version ${String(PLAN_VERSION)}`;

/** The note the download route serves; it differs from the preview so the two sources are told apart. */
const DOWNLOADED_NOTE =
  "# Journey export\n\nThe note the server filed reads: café — résumé, one line per section.\n";

/** The Markdown the render committed, including front matter, GFM, raw HTML and a Mermaid fence. */
const NOTE_MARKDOWN = [
  "---",
  "title: Journey export",
  "plan_version: 7",
  "---",
  "",
  "# Journey export",
  "",
  "One note rendered from an approved plan version; a non-ASCII word stays readable: café — résumé.",
  "",
  "| Objective | Week |",
  "| --- | --- |",
  "| objective:synthetic-01 | 1 |",
  "",
  "<script>window.__exportInjection = true;</script>",
  "",
  "```mermaid",
  "flowchart TD",
  "  A[Read the objective] --> B[Practise the task]",
  "```",
].join("\n");

/**
 * Builds the eight sections, one body per named section.
 * @param omit Section to leave out, proving an absent section is stated rather than filled in.
 * @returns One rendered section per named section, in the contract's order.
 */
function planSections(omit: PlanSection | null = null): PlanSectionContent[] {
  return PLAN_SECTIONS.filter((section) => section !== omit).map((section) => ({
    schema_version: 1,
    section,
    markdown: `## ${section}\n\nA synthetic body for the ${section} section.`,
    narrative: "A synthetic narrative the planner wrote for this section.",
  }));
}

/** The three appendices the note carries. */
const APPENDICES: PlanAppendixContent[] = [
  {
    schema_version: 1,
    appendix: "book_companion",
    markdown: "## Book companion\n\nA synthetic companion note.",
  },
  {
    schema_version: 1,
    appendix: "master_prompt",
    markdown: "## Master prompt\n\nA synthetic prompt.",
  },
  {
    schema_version: 1,
    appendix: "sources_and_assumptions",
    markdown: "## Sources and assumptions\n\nA synthetic note.",
  },
];

/** The sources behind the note: one readable, one unreadable and metadata-only. */
const SOURCE_MANIFEST: SourceManifestEntry[] = [
  {
    schema_version: 1,
    snapshot_id: SNAPSHOT_AVAILABLE,
    version: 2,
    title: "A synthetic published article",
    publisher: "Synthetic Press",
    locator: "https://sources.example.test/synthetic-article",
    fetched_at: "2026-11-02T09:00:00Z",
    access_state: "available",
    reuse_policy: "permitted",
    review: "accepted",
    pack_ids: [PACK_ID],
    objective_ids: [OBJECTIVE_A],
    unresolved_facets: [],
  },
  {
    schema_version: 1,
    snapshot_id: SNAPSHOT_PRIVATE,
    version: 1,
    title: "A private interview note",
    publisher: null,
    locator: "/imports/synthetic-interview-notes.md",
    fetched_at: "2026-11-04T07:30:00Z",
    access_state: "unavailable",
    reuse_policy: "metadata_only",
    review: "pending_review",
    pack_ids: [PACK_ID],
    objective_ids: [OBJECTIVE_B],
    unresolved_facets: ["publication_date"],
  },
];

/** The warnings the renderer raised, one of them carrying markup that must stay inert text. */
const WARNINGS: ExportWarning[] = [
  {
    schema_version: 1,
    code: "resource_unavailable",
    message:
      "The reading with a pending publication date could not be retrieved, so the section states that.",
  },
  {
    schema_version: 1,
    code: "objective_without_evidence",
    message:
      "No stored evidence covers objective:synthetic-02 yet. <script>window.__exportWarning = true;</script>",
  },
];

/** The one artefact the default render committed. */
const EXPORTED_NOTE: JourneyExport = {
  schema_version: 1,
  plan_id: PLAN_ID,
  plan_version: PLAN_VERSION,
  markdown: NOTE_MARKDOWN,
  content_hash: CONTENT_HASH,
  sections: planSections(),
  appendices: APPENDICES,
  source_manifest: SOURCE_MANIFEST,
  warnings: WARNINGS,
  master_prompt: {
    schema_version: 1,
    text: "Act as an anonymised tutor for this plan version.",
    objective_ids: [OBJECTIVE_A],
    source_snapshot_ids: [SNAPSHOT_AVAILABLE],
  },
};

/**
 * Builds the default artefact with a member replaced.
 * @param overrides Members to replace.
 * @returns A fresh export document.
 */
function artefactWith(overrides: Partial<JourneyExport> = {}): JourneyExport {
  return { ...EXPORTED_NOTE, ...overrides };
}

/**
 * Builds one render result.
 * @param overrides Members to replace in the default result.
 * @returns A fresh render result document.
 */
function renderResult(overrides: Partial<ExportRenderResult> = {}): ExportRenderResult {
  return {
    schema_version: 1,
    run_id: RUN_ID,
    replayed: false,
    export: EXPORTED_NOTE,
    ...overrides,
  };
}

/**
 * Wraps one render result in the envelope the render route answers with.
 * @param result Payload to serialise.
 * @returns The enveloped response.
 */
function renderResponse(result: ExportRenderResult = renderResult()): Response {
  return jsonResponse(201, {
    schema_version: 1,
    status: "complete",
    operation: "export_journey",
    run_id: result.run_id,
    result,
  });
}

/**
 * Builds the download response: UTF-8 bytes with the server's own attachment filename.
 *
 * The body is encoded to bytes rather than passed as a string so the test proves the client decodes
 * the server's bytes as UTF-8 instead of relying on the fixture's own encoding.
 * @param options Filename, the text to serve and the headers the route publishes.
 * @returns The download response.
 */
function noteResponse(
  options: {
    readonly filename?: string | null;
    readonly charset?: string | null;
    readonly body?: string;
  } = {},
): Response {
  const filename = options.filename === undefined ? DOWNLOAD_FILENAME : options.filename;
  const charset = options.charset === undefined ? "utf-8" : options.charset;
  const headers: Record<string, string> = {
    "Content-Type":
      charset === null ? "text/markdown" : `text/markdown; charset=${charset}`,
  };
  if (filename !== null) {
    headers["Content-Disposition"] = `attachment; filename="${filename}"`;
  }
  return new Response(new TextEncoder().encode(options.body ?? DOWNLOADED_NOTE), {
    status: 200,
    headers,
  });
}

/** Every request the test's stubs saw, in the order the page sent them. */
let requests: StubbedRequest[] = [];

/** Blobs and anchors the page handed to the browser; jsdom implements neither API itself. */
const handedToBrowser = {
  blobs: [] as Blob[],
  anchors: [] as HTMLAnchorElement[],
};

/**
 * Replaces the two browser APIs a download uses with recorders.
 *
 * jsdom implements neither object URLs nor file saving, so the test records the blob and the anchor
 * the page would have handed to the browser and asserts on those values. Nothing here stands in for
 * the page's behaviour: the page's own code path runs unchanged.
 */
function recordBrowserSave(): void {
  Object.defineProperty(URL, "createObjectURL", {
    configurable: true,
    value: (blob: Blob): string => {
      handedToBrowser.blobs.push(blob);
      return `blob:synthetic-${String(handedToBrowser.blobs.length)}`;
    },
  });
  Object.defineProperty(URL, "revokeObjectURL", {
    configurable: true,
    value: (): void => undefined,
  });
  vi.spyOn(HTMLElement.prototype, "click").mockImplementation(function (
    this: HTMLElement,
  ): void {
    if (this instanceof HTMLAnchorElement) {
      handedToBrowser.anchors.push(this);
    }
  });
}

/** What the page was mounted with, and the way a test changes its plan version. */
type MountedPage = {
  /** Re-mounts the page with another plan version pin, as a caller changing the prop would. */
  readonly rerender: (planVersion: number | null) => void;
};

/**
 * Mounts the page inside the shell's providers with one stubbed fetch table.
 *
 * The page reads the session for its CSRF token and takes the journey identifier and plan version
 * as props, so a test renders it inside the same providers the route table uses and stubs the
 * session route beside the export routes.
 * @param options Stubs to answer with, the plan version pin and whether the session answers.
 * @returns The mounted page's rerender function.
 */
function renderPage(
  options: {
    readonly stubs?: readonly ApiStub[];
    readonly planVersion?: number | null;
    readonly session?: "authenticated" | "pending";
  } = {},
): MountedPage {
  const sessionStub: ApiStub = {
    path: SESSION_PATH,
    respond: () =>
      options.session === "pending"
        ? new Promise<Response>(() => {
            // A session read that never settles keeps the page waiting for its request token.
          })
        : sessionResponse(),
  };
  const exportStubs = options.stubs ?? [
    { path: EXPORT_PATH, method: "POST", respond: () => renderResponse() },
  ];
  install(requests, [sessionStub, ...exportStubs]);

  const tree = (planVersion: number | null): JSX.Element => (
    <AppProviders>
      <SessionProvider>
        <ExportPage journeyId={JOURNEY_ID} planVersion={planVersion} />
      </SessionProvider>
    </AppProviders>
  );
  const planVersion = options.planVersion ?? null;
  const view = render(tree(planVersion));
  return { rerender: (next) => view.rerender(tree(next)) };
}

/**
 * Installs the test's fetch stub and clears the shared request log.
 * @param log Array the page's requests are recorded into.
 * @param stubs Answers to match in order.
 */
function install(log: StubbedRequest[], stubs: readonly ApiStub[]): void {
  log.length = 0;
  vi.stubGlobal(
    "fetch",
    stubFetch(
      stubs.map((stub) => ({
        ...stub,
        respond: (request: StubbedRequest) => {
          log.push(request);
          return stub.respond(request);
        },
      })),
    ),
  );
}

/**
 * Every recorded export request of one method, in the order the page sent them.
 *
 * The session read is a `GET` too, so the log is filtered by the route: an assertion about a
 * download must never be satisfied by the shell's session request.
 * @param method HTTP method the requests must carry.
 * @returns The matching requests, empty when the page sent none.
 */
function exportRequests(method: "POST" | "GET"): StubbedRequest[] {
  return requests.filter(
    (request) => request.method === method && request.url.startsWith(EXPORT_PATH),
  );
}

/**
 * One recorded export request of a given method.
 * @param method HTTP method the request must carry.
 * @returns The first matching request, or null when the page sent none.
 */
function requestOf(method: "POST" | "GET"): StubbedRequest | null {
  return exportRequests(method)[0] ?? null;
}

/**
 * Waits for the committed artefact's regions and returns the page's top-level region.
 * @returns The page region once the preview is rendered.
 */
async function readyPage(): Promise<HTMLElement> {
  await screen.findByRole("region", { name: "Preview of the committed note" });
  return screen.getByRole("region", { name: "Export" });
}

/**
 * Reads one region of the rendered artefact, failing the test when it is absent.
 * @param name Accessible name of the region.
 * @returns The region element.
 */
function region(name: string): HTMLElement {
  return screen.getByRole("region", { name });
}

/**
 * Reads the artefact's labelled regions in the order the document places them.
 *
 * The order is read from the rendered document rather than from a list the test wrote, so an
 * assertion about it is about the page: every `section` whose label is one of the requested names is
 * collected in document order. A name the page does not render is left out instead of failing here,
 * so the caller's equality assertion says which region is missing.
 * @param page The page region that holds the artefact.
 * @param names Accessible names of the regions the assertion is about.
 * @returns The requested names, in the order the page renders them.
 */
function regionOrder(page: HTMLElement, names: readonly string[]): string[] {
  const wanted = new Set(names);
  const order: string[] = [];
  for (const section of Array.from(page.querySelectorAll("section"))) {
    const labelId = section.getAttribute("aria-labelledby") ?? "";
    const label = document.getElementById(labelId)?.textContent?.trim() ?? "";
    if (wanted.has(label)) {
      order.push(label);
    }
  }
  return order;
}

/**
 * Lists the elements the Tab key meets inside one page, in the order it meets them.
 *
 * jsdom answers no sequential focus navigation, so the order is derived the way a browser builds it:
 * native links, enabled buttons and non-negative `tabindex` values, in document order. Nothing here
 * stands in for the page's behaviour — the elements and their order are the page's own — only for the
 * browser's decision about what is focusable.
 * @param page The page region to read.
 * @returns Every focusable element inside the page, in document order.
 */
function tabStops(page: HTMLElement): HTMLElement[] {
  return Array.from(
    page.querySelectorAll<HTMLElement>("a[href], button:not([disabled]), [tabindex]"),
  ).filter((element) => element.getAttribute("tabindex") !== "-1");
}

/** Every labelled region the ready state renders, in the settled reading order. */
const ARTEFACT_REGIONS = [
  "Download the note",
  "Warnings this render raised",
  "What this export leaves out",
  "The artefact this render filed",
  "Preview of the committed note",
  "The eight sections of the note",
  "Sources behind this note, by metadata only",
] as const;

/** Registers a fresh request log and browser recorder for every test. */
beforeEach(() => {
  requests = [];
  handedToBrowser.blobs = [];
  handedToBrowser.anchors = [];
  recordBrowserSave();
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("ExportPage", () => {
  it("previews the committed Markdown through the sanitised pipeline inside a bounded region", async () => {
    // Arrange
    renderPage();

    // Act
    const preview = await screen.findByRole("region", {
      name: "Preview of the committed note",
    });

    // Assert the artefact's own Markdown is rendered, GFM included.
    expect(preview.querySelector("table")).not.toBeNull();
    expect(preview.textContent).toContain("café — résumé");
    expect(within(preview).getByRole("heading", { level: 1, name: "Journey export" })).toBeDefined();
    // Raw HTML stays disabled, so neither the element nor its script reaches the page.
    expect(preview.querySelector("script")).toBeNull();
    expect(document.body.innerHTML).not.toContain("__exportInjection");
    // The Mermaid fence keeps this build's policy: its source is inert text with a notice.
    expect(within(preview).getByText(/Diagram renderer not enabled/)).toBeDefined();
    expect(within(preview).getByText(/flowchart TD/)).toBeDefined();
    // The region is a tab stop, so a note longer than the box scrolls by keyboard.
    expect(preview.getAttribute("tabindex")).toBe("0");
  });

  it("renders the note the render returned, without asking for a second rendering", async () => {
    // Arrange
    renderPage();
    await readyPage();

    // Act
    const renderRequest = requestOf("POST");

    // Assert one render was sent, the download route was not touched, and no storage was written.
    expect(exportRequests("POST")).toHaveLength(1);
    expect(renderRequest?.url).toBe(EXPORT_PATH);
    expect(renderRequest?.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(requestOf("GET")).toBeNull();
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
  });

  it("names all eight sections and marks each present or absent from the render's own list", async () => {
    // Arrange
    renderPage();
    await readyPage();

    // Act
    const panel = region("The eight sections of the note");
    const labels = [
      "Preparation strategy",
      "Weekly roadmap",
      "Main portfolio project",
      "Certification strategy",
      "Essential learning resources",
      "Interview preparation",
      "Progress tracking",
      "Personalised priorities",
    ];

    // Assert every named section is listed exactly once and marked present.
    expect(labels).toHaveLength(8);
    for (const label of labels) {
      expect(within(panel).getByText(label)).toBeDefined();
    }
    expect(within(panel).getAllByText("Present in this artefact")).toHaveLength(8);
    expect(within(panel).queryByText(/Absent from this artefact/)).toBeNull();
  });

  it("states an absent section rather than filling it in", async () => {
    // Arrange
    renderPage({
      stubs: [
        {
          path: EXPORT_PATH,
          method: "POST",
          respond: () =>
            renderResponse(renderResult({ export: artefactWith({ sections: planSections("interview_preparation") }) })),
        },
      ],
    });
    await readyPage();

    // Act
    const panel = region("The eight sections of the note");

    // Assert the absent section is named and stated, and the other seven stay present.
    expect(within(panel).getByText("Interview preparation")).toBeDefined();
    expect(within(panel).getAllByText(/Absent from this artefact/)).toHaveLength(1);
    expect(within(panel).getAllByText("Present in this artefact")).toHaveLength(7);
    expect(within(panel).queryByText(/Interview preparation\n/)).toBeNull();
  });

  it("lists every warning with its own code and message, verbatim", async () => {
    // Arrange
    renderPage();
    await readyPage();

    // Act
    const panel = region("Warnings this render raised");

    // Assert both codes and messages are rendered as text, including the markup that stays inert.
    for (const warning of WARNINGS) {
      expect(within(panel).getByText(warning.code)).toBeDefined();
      expect(within(panel).getByText(warning.message)).toBeDefined();
    }
    expect(panel.querySelector("script")).toBeNull();
    expect(within(panel).getAllByRole("listitem")).toHaveLength(2);
  });

  it("states that the render reported no warning when the list is empty", async () => {
    // Arrange
    renderPage({
      stubs: [
        {
          path: EXPORT_PATH,
          method: "POST",
          respond: () => renderResponse(renderResult({ export: artefactWith({ warnings: [] }) })),
        },
      ],
    });
    await readyPage();

    // Act
    const panel = region("Warnings this render raised");

    // Assert the empty list is stated rather than left blank.
    expect(within(panel).getByText("The render reported no warning.")).toBeDefined();
    expect(within(panel).queryAllByRole("listitem")).toHaveLength(0);
  });

  it("shows the sources by metadata only, with rights, review state and timestamps", async () => {
    // Arrange
    renderPage();
    await readyPage();

    // Act
    const panel = region("Sources behind this note, by metadata only");

    // Assert each entry names the source and what may be done with it, and no passage at all.
    expect(within(panel).getByText("A synthetic published article")).toBeDefined();
    expect(within(panel).getByText("A private interview note")).toBeDefined();
    expect(within(panel).getByText("https://sources.example.test/synthetic-article")).toBeDefined();
    expect(within(panel).getByText("/imports/synthetic-interview-notes.md")).toBeDefined();
    expect(within(panel).getByText("Synthetic Press")).toBeDefined();
    expect(within(panel).getByText("The manifest records no publisher for this source")).toBeDefined();
    expect(within(panel).getByText("Reuse permitted under its policy")).toBeDefined();
    expect(within(panel).getByText("Metadata only; the export carries no source text")).toBeDefined();
    expect(within(panel).getByText("Accepted as pack evidence")).toBeDefined();
    expect(within(panel).getByText("Pending review; not usable as evidence yet")).toBeDefined();
    expect(within(panel).getByText("2026-11-02T09:00:00Z")).toBeDefined();
    expect(within(panel).getByText("publication_date")).toBeDefined();
    expect(within(panel).getByText(SNAPSHOT_PRIVATE)).toBeDefined();
    expect(panel.textContent).not.toContain("A sentence from the source");
  });

  it("states the sources as absent when the render carried no manifest entry", async () => {
    // Arrange
    renderPage({
      stubs: [
        {
          path: EXPORT_PATH,
          method: "POST",
          respond: () =>
            renderResponse(renderResult({ export: artefactWith({ source_manifest: [] }) })),
        },
      ],
    });
    await readyPage();

    // Act
    const panel = region("Sources behind this note, by metadata only");

    // Assert the empty manifest is stated rather than left blank.
    expect(within(panel).getByText("The render carried no source manifest entry.")).toBeDefined();
  });

  it("states what the export leaves out for privacy and claims nothing further", async () => {
    // Arrange
    renderPage({ planVersion: PLAN_VERSION });
    await readyPage();

    // Act
    const panel = region("What this export leaves out");
    const text = panel.textContent ?? "";

    // Assert both omissions are stated in the page's own words, in readable prose.
    expect(text).toContain("without them: include_submitted_answers is false");
    expect(text).toContain("No answer you wrote is in the note or in its manifest");
    expect(text).toContain("The source manifest is metadata only");
    expect(text).toContain("no passage, no excerpt and no private text");
    expect(text).toContain("It does not judge whether the export covers everything");

    // Assert the render request never asks for answers either.
    const renderRequest = requestOf("POST");
    expect(renderRequest?.body).toEqual({ plan_version: PLAN_VERSION });
  });

  it("shows the plan, version, run and content fingerprint of the artefact", async () => {
    // Arrange
    renderPage();
    await readyPage();

    // Act
    const panel = region("The artefact this render filed");

    // Assert the artefact's own identity is shown, and the fingerprint is not presented as a measure.
    expect(within(panel).getByText(PLAN_ID)).toBeDefined();
    expect(within(panel).getByText(String(PLAN_VERSION))).toBeDefined();
    expect(within(panel).getByText(RUN_ID)).toBeDefined();
    expect(within(panel).getByText(CONTENT_HASH)).toBeDefined();
    expect(within(panel).getByText(/It identifies the artefact and says nothing about its quality/)).toBeDefined();
    expect(within(panel).getByText(/This request rendered and filed the note under this plan version/)).toBeDefined();
  });

  it("states that a replayed render filed nothing new", async () => {
    // Arrange
    renderPage({
      stubs: [
        {
          path: EXPORT_PATH,
          method: "POST",
          respond: () => renderResponse(renderResult({ replayed: true })),
        },
      ],
    });
    await readyPage();

    // Act
    const panel = region("The artefact this render filed");

    // Assert the replay is stated, and it replaces the "rendered and filed" sentence.
    expect(within(panel).getByText(/This request replayed the artefact its key already committed/)).toBeDefined();
    expect(within(panel).queryByText(/This request rendered and filed the note/)).toBeNull();
  });

  it("puts the download and its plan version before the preview", async () => {
    // Arrange
    renderPage({ planVersion: PLAN_VERSION });

    // Act
    const page = await readyPage();
    const download = region("Download the note");

    // Assert the action leads the artefact in the settled reading order, and its version and served
    // name sit beside the control.
    const order = regionOrder(page, ARTEFACT_REGIONS);
    expect(order).toEqual([...ARTEFACT_REGIONS]);
    expect(order[0]).toBe("Download the note");
    expect(order.indexOf("Download the note")).toBeLessThan(
      order.indexOf("Preview of the committed note"),
    );
    const labels = Array.from(download.querySelectorAll("dt"), (term) => term.textContent);
    expect(labels).toEqual(["Plan version", "Served filename"]);
    const values = Array.from(download.querySelectorAll("dd"), (value) => value.textContent);
    expect(values[0]).toBe(String(PLAN_VERSION));
    expect(values[1]).toContain(DOWNLOAD_FILENAME);
    // The action is the first focusable element of the artefact, before the preview's tab stop.
    expect(tabStops(page)[0]).toBe(
      screen.getByRole("button", { name: DOWNLOAD_BUTTON_NAME }),
    );
  });

  it("shows the render's warnings and omissions before the preview", async () => {
    // Arrange
    renderPage();

    // Act
    const page = await readyPage();
    const order = regionOrder(page, ARTEFACT_REGIONS);

    // Assert the material warnings and the omissions are readable before the note is previewed,
    // and neither is behind a control the reader has to open.
    expect(order.indexOf("Warnings this render raised")).toBeLessThan(
      order.indexOf("Preview of the committed note"),
    );
    expect(order.indexOf("What this export leaves out")).toBeLessThan(
      order.indexOf("Preview of the committed note"),
    );
    const warnings = region("Warnings this render raised");
    expect(within(warnings).queryByRole("button")).toBeNull();
    for (const warning of WARNINGS) {
      expect(within(warnings).getByText(warning.message)).toBeDefined();
    }
    expect(region("What this export leaves out").textContent).toContain(
      "The source manifest is metadata only",
    );
  });

  it("keeps the committed filename and byte path unchanged", async () => {
    // Arrange
    renderPage({
      planVersion: PLAN_VERSION,
      stubs: [
        { path: EXPORT_PATH, method: "POST", respond: () => renderResponse() },
        { path: DOWNLOAD_PATH, method: "GET", respond: () => noteResponse() },
      ],
    });
    await readyPage();
    const download = region("Download the note");

    // Act
    fireEvent.click(screen.getByRole("button", { name: DOWNLOAD_BUTTON_NAME }));
    await screen.findByText(/The download started with the filename/);

    // Assert the promised name is the served name and the browser still got the server's bytes.
    // The panel names the served file twice once the download lands: in the copy and in the outcome.
    expect(within(download).getAllByText(DOWNLOAD_FILENAME)).toHaveLength(2);
    const servedIndex = Array.from(download.querySelectorAll("dt")).findIndex(
      (term) => term.textContent === "Served filename",
    );
    expect(servedIndex).toBe(1);
    expect(download.querySelectorAll("dd")[servedIndex]?.textContent).toContain(DOWNLOAD_FILENAME);
    expect(exportRequests("POST")).toHaveLength(1);
    expect(exportRequests("GET")).toHaveLength(1);
    expect(requestOf("GET")?.url).toBe(DOWNLOAD_PATH);
    expect(handedToBrowser.anchors[0]?.download).toBe(DOWNLOAD_FILENAME);
    expect(await handedToBrowser.blobs[0]?.text()).toBe(DOWNLOADED_NOTE);
  });

  it("keeps every control keyboard reachable in the new order", async () => {
    // Arrange
    renderPage();

    // Act
    const page = await readyPage();
    const stops = tabStops(page);
    const downloadButton = screen.getByRole("button", { name: DOWNLOAD_BUTTON_NAME });
    const preview = region("Preview of the committed note");

    // Assert the download is the first stop on the page and comes before the preview's own stop.
    expect(stops[0]).toBe(downloadButton);
    expect(stops).toContain(preview);
    expect(stops.indexOf(downloadButton)).toBeLessThan(stops.indexOf(preview));
    // Assert every stop accepts focus and the control is a native, enabled button, so the order a
    // keyboard walks is the order the page renders and nothing in it is inert.
    for (const stop of stops) {
      stop.focus();
      expect(document.activeElement).toBe(stop);
    }
    expect(downloadButton.tagName).toBe("BUTTON");
    expect(downloadButton.hasAttribute("disabled")).toBe(false);
    expect(within(page).getAllByRole("button")).toEqual([downloadButton]);
  });

  it("downloads the filed note as UTF-8 Markdown under the server's filename", async () => {
    // Arrange
    renderPage({
      planVersion: PLAN_VERSION,
      stubs: [
        { path: EXPORT_PATH, method: "POST", respond: () => renderResponse() },
        { path: DOWNLOAD_PATH, method: "GET", respond: () => noteResponse() },
      ],
    });
    await readyPage();

    // Act
    fireEvent.click(screen.getByRole("button", { name: DOWNLOAD_BUTTON_NAME }));
    await screen.findByText(/The download started with the filename/);

    // Assert the download route was read, not the preview, and the browser got the server's file.
    const download = requestOf("GET");
    expect(exportRequests("GET")).toHaveLength(1);
    expect(download?.url).toBe(DOWNLOAD_PATH);
    expect(download?.headers.get("Accept")).toBe("text/markdown");
    const blob = handedToBrowser.blobs[0];
    const anchor = handedToBrowser.anchors[0];
    expect(blob).toBeDefined();
    expect(anchor).toBeDefined();
    expect(anchor?.download).toBe(DOWNLOAD_FILENAME);
    expect(blob?.type).toBe("text/markdown;charset=utf-8");
    expect(await blob?.text()).toBe(DOWNLOADED_NOTE);
    const panel = region("Download the note");
    // The panel promises the name the server declares, not the vault destination name, and states it
    // twice once the download lands: in the copy and in the announced outcome.
    expect(panel.textContent).toContain(`the server sends it as ${DOWNLOAD_FILENAME}`);
    expect(panel.textContent).toContain("is the name you may save it as in a vault");
    expect(within(panel).getAllByText(DOWNLOAD_FILENAME)).toHaveLength(2);
  });

  it("downloads the version the artefact was filed under when the page pinned none", async () => {
    // Arrange
    renderPage({
      planVersion: null,
      stubs: [
        { path: EXPORT_PATH, method: "POST", respond: () => renderResponse() },
        { path: DOWNLOAD_PATH, method: "GET", respond: () => noteResponse() },
      ],
    });
    await readyPage();
    const renderRequest = requestOf("POST");

    // Act
    fireEvent.click(screen.getByRole("button", { name: DOWNLOAD_BUTTON_NAME }));
    await screen.findByText(/The download started with the filename/);

    // Assert the body pinned nothing and the download addressed the filed version.
    expect(renderRequest?.body).toEqual({});
    expect(requestOf("GET")?.url).toBe(DOWNLOAD_PATH);
  });

  it("announces a failed download and keeps the preview", async () => {
    // Arrange
    renderPage({
      stubs: [
        { path: EXPORT_PATH, method: "POST", respond: () => renderResponse() },
        {
          path: DOWNLOAD_PATH,
          method: "GET",
          respond: () =>
            jsonResponse(
              404,
              failureBody("NOT_FOUND", "The requested record is not available."),
            ),
        },
      ],
    });
    await readyPage();

    // Act
    fireEvent.click(screen.getByRole("button", { name: DOWNLOAD_BUTTON_NAME }));
    const alert = await screen.findByRole("alert");

    // Assert the failure is announced and no file was handed to the browser.
    expect(
      within(alert).getByRole("heading", { level: 3, name: "The note could not be downloaded" }),
    ).toBeDefined();
    expect(within(alert).getByText("NOT_FOUND")).toBeDefined();
    expect(handedToBrowser.anchors).toHaveLength(0);
    expect(region("Preview of the committed note")).toBeDefined();
    expect(screen.getByText(/One note rendered from an approved plan version/)).toBeDefined();
  });

  it("refuses a download whose declared charset is not UTF-8", async () => {
    // Arrange
    renderPage({
      stubs: [
        { path: EXPORT_PATH, method: "POST", respond: () => renderResponse() },
        {
          path: DOWNLOAD_PATH,
          method: "GET",
          respond: () => noteResponse({ charset: "iso-8859-1" }),
        },
      ],
    });
    await readyPage();

    // Act
    fireEvent.click(screen.getByRole("button", { name: DOWNLOAD_BUTTON_NAME }));
    const alert = await screen.findByRole("alert");

    // Assert the wrong charset is a typed readable failure, not a mojibake file.
    expect(within(alert).getByText("INTERNAL")).toBeDefined();
    expect(handedToBrowser.blobs).toHaveLength(0);
  });

  it("refuses a download the server did not name, rather than inventing a filename", async () => {
    // Arrange
    renderPage({
      stubs: [
        { path: EXPORT_PATH, method: "POST", respond: () => renderResponse() },
        {
          path: DOWNLOAD_PATH,
          method: "GET",
          respond: () => noteResponse({ filename: null }),
        },
      ],
    });
    await readyPage();

    // Act
    fireEvent.click(screen.getByRole("button", { name: DOWNLOAD_BUTTON_NAME }));
    const alert = await screen.findByRole("alert");

    // Assert an unnamed file is a failure, and no file of this page's own naming is saved.
    expect(within(alert).getByText("INTERNAL")).toBeDefined();
    expect(handedToBrowser.blobs).toHaveLength(0);
    expect(handedToBrowser.anchors).toHaveLength(0);
  });

  it("offers no download until a render has filed the note", async () => {
    // Arrange
    renderPage({
      stubs: [
        {
          path: EXPORT_PATH,
          method: "POST",
          respond: () =>
            new Promise<Response>(() => {
              // A render that never settles keeps the page in its pending state.
            }),
        },
      ],
    });

    // Act
    await waitFor(() => {
      expect(screen.getByRole("status").textContent).toContain("Rendering the export note");
    });

    // Assert the pending render is announced and nothing is offered to download.
    expect(screen.queryByRole("button", { name: /Download/ })).toBeNull();
    expect(screen.queryByRole("region", { name: "Preview of the committed note" })).toBeNull();
  });

  it("refuses an oversized export without offering a partial artefact", async () => {
    // Arrange
    renderPage({
      stubs: [
        {
          path: EXPORT_PATH,
          method: "POST",
          respond: () =>
            jsonResponse(
              413,
              failureBody("PAYLOAD_TOO_LARGE", "The export is over its byte budget.", {
                details: { limit: 262144 },
              }),
            ),
        },
      ],
    });

    // Act
    const alert = await screen.findByRole("alert");

    // Assert the refusal is announced as a refusal, with no preview and no download.
    expect(
      within(alert).getByRole("heading", {
        level: 2,
        name: "The export was refused, not truncated",
      }),
    ).toBeDefined();
    expect(alert.textContent).toContain("Reported error code: PAYLOAD_TOO_LARGE");
    expect(alert.textContent).toContain("not looking at a shortened note");
    expect(alert.textContent).toContain("no partial or truncated file to download here");
    expect(screen.queryByRole("region", { name: "Preview of the committed note" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Download/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Render/ })).toBeNull();
    await waitFor(() => {
      expect(document.activeElement).toBe(alert);
    });
  });

  it("announces a plan version that moved on without offering a retry that cannot succeed", async () => {
    // Arrange
    renderPage({
      stubs: [
        {
          path: EXPORT_PATH,
          method: "POST",
          respond: () =>
            jsonResponse(
              409,
              failureBody("STALE_VERSION", "The version has moved on.", {
                details: { expected_version: 7, actual_version: 8 },
              }),
            ),
        },
      ],
    });

    // Act
    const alert = await screen.findByRole("alert");

    // Assert the moved-on version is its own state, with no artefact and no retry.
    expect(
      within(alert).getByRole("heading", {
        level: 2,
        name: "The plan moved on from this version",
      }),
    ).toBeDefined();
    expect(alert.textContent).toContain("Reported error code: STALE_VERSION");
    expect(within(alert).queryByRole("button")).toBeNull();
    expect(screen.queryByRole("region", { name: "Preview of the committed note" })).toBeNull();
    await waitFor(() => {
      expect(document.activeElement).toBe(alert);
    });
  });

  it("states that no plan version is available to render", async () => {
    // Arrange
    renderPage({
      stubs: [
        {
          path: EXPORT_PATH,
          method: "POST",
          respond: () =>
            jsonResponse(
              404,
              failureBody("NOT_FOUND", "The requested record is not available."),
            ),
        },
      ],
    });

    // Act
    const absent = await screen.findByRole("region", {
      name: "No export to render for this plan version",
    });

    // Assert the absence is stated, not substituted, and no control suggests a file exists.
    expect(absent).toBeDefined();
    expect(within(absent).getByRole("status").textContent).toContain(
      "does not show this session a journey or an approved plan version",
    );
    expect(within(absent).queryByRole("button")).toBeNull();
    expect(screen.queryByRole("region", { name: "Preview of the committed note" })).toBeNull();
  });

  it("announces a refused session without offering a retry that cannot succeed", async () => {
    // Arrange
    renderPage({
      stubs: [
        {
          path: EXPORT_PATH,
          method: "POST",
          respond: () =>
            jsonResponse(
              401,
              failureBody("UNAUTHENTICATED", "Sign in again.", { retryable: false }),
            ),
        },
      ],
    });

    // Act
    const alert = await screen.findByRole("alert");

    // Assert the refusal is announced, and nothing offers to repeat it.
    expect(
      within(alert).getByRole("heading", { level: 2, name: "Your session was refused" }),
    ).toBeDefined();
    expect(within(alert).queryByRole("button")).toBeNull();
    await waitFor(() => {
      expect(document.activeElement).toBe(alert);
    });
  });

  it("announces an unreadable render instead of rendering its contents", async () => {
    // Arrange
    renderPage({
      stubs: [
        {
          path: EXPORT_PATH,
          method: "POST",
          respond: () =>
            jsonResponse(
              201,
              { schema_version: 1, status: "complete", result: { plan_id: PLAN_ID } },
            ),
        },
      ],
    });

    // Act
    const alert = await screen.findByRole("alert");

    // Assert the incomplete document is a typed failure, not a partial artefact.
    expect(
      within(alert).getByRole("heading", {
        level: 2,
        name: "The export could not be rendered",
      }),
    ).toBeDefined();
    expect(within(alert).getByText("INTERNAL")).toBeDefined();
    expect(screen.queryByRole("region", { name: "Preview of the committed note" })).toBeNull();
  });

  it("announces a non-JSON failure without echoing the foreign body", async () => {
    // Arrange
    renderPage({
      stubs: [
        {
          path: EXPORT_PATH,
          method: "POST",
          respond: () =>
            new Response("<html><body>Bad gateway</body></html>", {
              status: 502,
              headers: { "Content-Type": "text/html" },
            }),
        },
      ],
    });

    // Act
    const alert = await screen.findByRole("alert");

    // Assert the foreign page is neither rendered nor repeated as the failure's text.
    expect(screen.queryByText(/Bad gateway/i)).toBeNull();
    expect(within(alert).getByText("INTERNAL")).toBeDefined();
  });

  it("reuses one replay key for a retried render and mints a new one for a changed version", async () => {
    // Arrange
    const keys: string[] = [];
    const bodies: unknown[] = [];
    let calls = 0;
    const stubs: readonly ApiStub[] = [
      {
        path: EXPORT_PATH,
        method: "POST",
        respond: (request) => {
          calls += 1;
          keys.push(request.headers.get("Idempotency-Key") ?? "");
          bodies.push(request.body);
          return calls === 1
            ? jsonResponse(
                503,
                failureBody("PROVIDER_UNAVAILABLE", "Try the same request again.", {
                  retryable: true,
                }),
              )
            : renderResponse();
        },
      },
    ];
    const page = renderPage({ planVersion: PLAN_VERSION, stubs });

    // Act: the retry of the same request, then a render of another plan version.
    await screen.findByRole("alert");
    fireEvent.click(screen.getByRole("button", { name: "Render the export again" }));
    await readyPage();
    page.rerender(PLAN_VERSION + 1);
    await waitFor(() => {
      expect(keys).toHaveLength(3);
    });

    // Assert the retry presented the first key, and a changed version minted another one.
    expect(keys[0]).not.toBe("");
    expect(keys[1]).toBe(keys[0]);
    expect(keys[2]).not.toBe(keys[0]);
    expect(bodies[0]).toEqual({ plan_version: PLAN_VERSION });
    expect(bodies[2]).toEqual({ plan_version: PLAN_VERSION + 1 });
  });

  it("announces a retryable failure with one retry control", async () => {
    // Arrange
    renderPage({
      stubs: [
        {
          path: EXPORT_PATH,
          method: "POST",
          respond: () =>
            jsonResponse(
              503,
              failureBody("PROVIDER_UNAVAILABLE", "Rendering had to stop.", { retryable: true }),
            ),
        },
      ],
    });

    // Act
    const alert = await screen.findByRole("alert");

    // Assert the failure is announced with one retry control and no preview.
    expect(within(alert).getByText("PROVIDER_UNAVAILABLE")).toBeDefined();
    expect(within(alert).getAllByRole("button")).toHaveLength(1);
    expect(within(alert).getByRole("button", { name: "Render the export again" })).toBeDefined();
    expect(screen.queryByRole("region", { name: "Preview of the committed note" })).toBeNull();
    await waitFor(() => {
      expect(document.activeElement).toBe(alert);
    });
  });

  it("waits for the session's request token instead of sending a render without one", async () => {
    // Arrange
    renderPage({ session: "pending" });

    // Act
    const waiting = screen.getByRole("region", {
      name: "Waiting for a signed-in session",
    });

    // Assert nothing was requested and no note was claimed.
    expect(within(waiting).getByRole("status").textContent).toContain(
      "Nothing has been requested yet",
    );
    expect(requestOf("POST")).toBeNull();
    expect(screen.queryByRole("region", { name: "Preview of the committed note" })).toBeNull();
  });

  it("keeps one top-level heading and a labelled landmark for every region", async () => {
    // Arrange
    renderPage();
    await readyPage();

    // Act
    const page = screen.getByRole("region", { name: "Export" });
    const preview = region("Preview of the committed note");
    const headingsOutsidePreview = within(page)
      .getAllByRole("heading", { level: 1 })
      .filter((heading) => !preview.contains(heading));

    // Assert one page-level heading, the artefact's own title stays inside the preview, and
    // every region of the settled order is a landmark under its own name exactly once.
    expect(headingsOutsidePreview).toHaveLength(1);
    expect(headingsOutsidePreview[0]).toBe(
      screen.getByRole("heading", { level: 1, name: "Export" }),
    );
    expect(
      within(preview).getByRole("heading", { level: 1, name: "Journey export" }),
    ).toBeDefined();
    for (const name of ARTEFACT_REGIONS) {
      expect(screen.getAllByRole("region", { name })).toHaveLength(1);
    }
    expect(screen.getByRole("button", { name: DOWNLOAD_BUTTON_NAME }).tagName).toBe("BUTTON");
    // The preview is the page's own tab stop; the only other ones are blocks the Markdown renderer
    // makes focusable because they scroll on their own: a fenced block (`PRE`) and the gutter around
    // a published table, which scrolls sideways instead of widening the document. The gutter is
    // identified by the table it wraps rather than by a class name, because a CSS-module class is
    // hashed in the test build and a control that merely happened to be a `DIV` cannot satisfy this.
    const stops = Array.from(page.querySelectorAll('[tabindex="0"]'));
    expect(stops).toContain(preview);
    for (const stop of stops) {
      const isTableGutter = stop.tagName === "DIV" && stop.querySelector("table") !== null;
      expect(stop === preview || stop.tagName === "PRE" || isTableGutter).toBe(true);
    }
  });

  it("adds no score, percentage, readiness claim or completeness total to the artefact", async () => {
    // Arrange
    renderPage();
    await readyPage();

    // Act
    const page = screen.getByRole("region", { name: "Export" });
    const text = page.textContent ?? "";

    // Assert no invented number or judgement appears anywhere on the page.
    expect(page.querySelector("progress")).toBeNull();
    expect(text).not.toMatch(/\d+%/);
    expect(text).not.toMatch(/\bscore\b/i);
    expect(text).not.toMatch(/percentage/i);
    expect(text).not.toMatch(/\bchance\b/i);
    expect(text).not.toMatch(/probability/i);
    expect(text).not.toMatch(/employab/i);
    expect(text).not.toMatch(/\d+\s+of\s+\d+/);
  });
});
