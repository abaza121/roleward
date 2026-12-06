import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { SessionView } from "../../api/client";
import type {
  LearningNotebook,
  LessonSourcePack,
  NotebookDocument,
  NotebookSelectionResult,
  NotebookSource,
  PackPreparation,
  PackSource,
  ResearchRun,
  SourceEvaluation,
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

/**
 * Component tests for the notebook sources panel.
 *
 * Every value here is synthetic: the identifiers are invented, the titles describe an invented
 * documentation page, the publisher is the reserved `.test` domain, and the hashes are repeated
 * digits rather than digests of anything. The fixtures are built as the generated documents the
 * routes publish, so a test fails on the panel's behaviour rather than on a hand-built shape that
 * drifted from the contract.
 *
 * The claims these tests make are the card's acceptance criteria: every source the notebook returns
 * is listed with its published state, an evaluated source states its origin from the published
 * card, visibility and search mode, `ready`, `limited` and `blocked` are three renderings that never
 * collapse into one another, the research run is reported as it was recorded with no invented
 * rationale, a revision carries the full lists at the version the read returned, a stale version
 * keeps the learner's draft and never re-sends, a retry disables the panel and leaves the displayed
 * pack alone on failure, and a missing session, a foreign journey and an unreadable body are each
 * announced instead of leaving a blank panel.
 */

/** Journey the panel is opened for. */
const JOURNEY_ID = "journey:0190f3a0-0000-7000-8000-abcdefabcdef";

/** Activity whose pack the panel prepares. */
const ACTIVITY_ID = "activity:0190f3a0-1000-7000-8000-abcdefabcdef";

/** Objective the pack serves, as the plan published it. */
const OBJECTIVE_ID = "objective:0190f3a0-2000-7000-8000-abcdefabcdef";

/** Approved plan the notebook is pinned to. */
const PLAN_ID = "plan:0190f3a0-3000-7000-8000-abcdefabcdef";

/** Shared documentation source the notebook selects. */
const DOC_SOURCE_ID = "source:0190f3a0-4000-7000-8000-abcdefabcdef";

/** Journey-private uploaded source the notebook excludes. */
const PRIVATE_SOURCE_ID = "source:0190f3a0-5000-7000-8000-abcdefabcdef";

/** Source a live research run discovered for the pack. */
const RESEARCH_SOURCE_ID = "source:0190f3a0-6000-7000-8000-abcdefabcdef";

/** Identifier of the pack the runtime prepared. */
const PACK_ID = "pack:0190f3a0-7000-7000-8000-abcdefabcdef";

/** Identifier of the research run the preparation spent. */
const RUN_ID = "run:0190f3a0-8000-7000-8000-abcdefabcdef";

/** Facet the pack's coverage report names. */
const FIRST_FACET = "synthetic facet one";

/** Second facet the pack's coverage report names. */
const SECOND_FACET = "synthetic facet two";

/** Notebook version the read returns, which a revision must assert. */
const NOTEBOOK_VERSION = 3;

/** Title of the shared documentation source. */
const DOC_TITLE = "Synthetic documentation page";

/** Title of the journey-private source. */
const PRIVATE_TITLE = "Synthetic private note";

/** Reason the test learner types for their selection change. */
const LEARNER_REASON = "I only want the documentation page in this selection.";

/** Path of the journey's notebook read and its selection collection. */
const NOTEBOOK_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/notebook`;

/** Path of that journey's selection revision. */
const SELECTION_PATH = `${NOTEBOOK_PATH}/selection`;

/** Path of that activity's pack preparation. */
const PREPARE_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/activities/${encodeURIComponent(ACTIVITY_ID)}/prepare`;

/** The requests each stubbed route received, so a test can prove what the panel sent. */
type Recorder = {
  /** Notebook reads, including the one a committed revision repeats. */
  readonly reads: StubbedRequest[];
  /** Pack preparations, including every explicit retry. */
  readonly preparations: StubbedRequest[];
  /** Selection revisions the panel sent. */
  readonly revisions: StubbedRequest[];
};

/** Answers a test replaces, one per stubbed route. */
type Answers = {
  /** Response for a notebook read; the happy path when omitted. */
  readonly notebook?: ApiStub["respond"];
  /** Response for a pack preparation; the happy path when omitted. */
  readonly prepare?: ApiStub["respond"];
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
 * Reads the whole rendered panel as one string.
 * @returns The normalised text of the panel region.
 */
function panelText(): string {
  return normalised(screen.getByRole("region", { name: "Sources for this objective" }).textContent);
}

/**
 * Reports whether a form control is disabled.
 * @param element Control the test looked up by its role or label.
 * @returns True when the control itself is disabled.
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
 * Reports whether a radio or checkbox is checked.
 * @param element Control the test looked up by its role.
 * @returns True when the control is checked.
 */
function isChecked(element: HTMLElement): boolean {
  return element instanceof HTMLInputElement && element.checked;
}

/**
 * Reads the value of one description-list entry by the term that names it.
 *
 * A `dt` and its `dd` are separate elements, so reading the list's whole text would run the term
 * and its value together; this pairs them the way the document nests them.
 * @param scope Element whose description lists are read.
 * @param term Term naming the entry, for example `Queries allowed`.
 * @returns The normalised value, or null when no entry has that term.
 */
function factValue(scope: HTMLElement, term: string): string | null {
  const items = [...scope.querySelectorAll("dt, dd")];
  const index = items.findIndex((item) => normalised(item.textContent) === term);
  const value = index < 0 ? undefined : items[index + 1];
  if (value === undefined || !(value instanceof HTMLElement) || value.tagName !== "DD") {
    return null;
  }
  return normalised(value.textContent);
}

/**
 * Reads one coverage row's text from the table whose caption names it.
 * @param scope Element whose tables are read.
 * @param caption Accessible name of the table, which is its caption text.
 * @param facet Facet label in the row's first cell.
 * @returns The normalised row text, or an empty string when no row names that facet.
 */
function coverageRow(scope: HTMLElement, caption: string, facet: string): string {
  const table = within(scope).getByRole("table", { name: caption });
  const row = [...table.querySelectorAll("tr")].find(
    (candidate) => normalised(candidate.querySelector("td")?.textContent) === facet,
  );
  return normalised(row?.textContent);
}

/**
 * Builds one snapshot with the members the panel reads.
 * @param overrides Members to replace in the synthetic default.
 * @returns The snapshot document.
 */
function snapshot(overrides: Partial<SourceSnapshot> = {}): SourceSnapshot {
  return {
    schema_version: 1,
    id: DOC_SOURCE_ID,
    version: 1,
    kind: "documentation",
    title: DOC_TITLE,
    publisher: "Synthetic Publisher",
    locator: "https://example.test/docs/synthetic",
    access_state: "available",
    reuse_policy: "permitted",
    extraction_status: "extracted",
    content_hash: "a".repeat(64),
    fetched_at: "2026-12-01T09:00:00Z",
    applicability: "synthetic-web-front-end",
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
    readonly excluded?: string[];
  } = {},
): NotebookDocument {
  const sources = options.sources ?? [notebookSource()];
  const notebook: LearningNotebook = {
    schema_version: 1,
    journey_id: JOURNEY_ID,
    plan_id: PLAN_ID,
    plan_version: 2,
    selected_snapshot_ids: [...(options.selected ?? [DOC_SOURCE_ID])],
    excluded_snapshot_ids: [...(options.excluded ?? [])],
    active_packs: [],
    note_ids: [],
  };
  return {
    schema_version: 1,
    notebook,
    version: options.version ?? NOTEBOOK_VERSION,
    sources: [...sources],
  };
}

/**
 * Builds one reviewed evaluation of a snapshot.
 * @param snapshotId Snapshot the evaluation reviews.
 * @param overrides Members to replace in the synthetic default.
 * @returns The evaluation document.
 */
function evaluation(
  snapshotId: string,
  overrides: Partial<SourceEvaluation> = {},
): SourceEvaluation {
  return {
    schema_version: 1,
    snapshot_id: snapshotId,
    authority: "primary",
    decision: "accepted",
    relevance: "It documents the synthetic front-end the objective teaches.",
    licence_review_evidence: "The synthetic fixture records a permission for reuse.",
    reasons: ["It is the source the synthetic fixture records."],
    applicable_technology_ids: ["technology:synthetic-web-front-end"],
    ...overrides,
  };
}

/**
 * Builds one source the preparation assessed.
 * @param options Snapshot, card state and excerpt availability.
 * @returns The pack source view.
 */
function packSource(
  options: {
    readonly snapshot?: SourceSnapshot;
    readonly card?: PackSource["card"];
    readonly stored?: boolean;
    readonly excerpt?: boolean;
    readonly passages?: readonly string[];
    readonly authority?: SourceEvaluation["authority"];
    readonly decision?: SourceEvaluation["decision"];
  } = {},
): PackSource {
  const source = options.snapshot ?? snapshot();
  return {
    schema_version: 1,
    card: options.card ?? "selected",
    coverage_passage_ids: [...(options.passages ?? ["passage:synthetic-01"])],
    evaluation: evaluation(source.id, {
      authority: options.authority ?? "primary",
      decision: options.decision ?? "accepted",
    }),
    excerpt_available: options.excerpt ?? true,
    snapshot: source,
    stored: options.stored ?? true,
  };
}

/**
 * Builds one immutable pack.
 * @param options Status, reasons, unresolved facets and the coverage states to report.
 * @returns The pack document.
 */
function lessonPack(
  options: {
    readonly status?: LessonSourcePack["status"];
    readonly reasons?: readonly string[];
    readonly unresolved?: readonly string[];
    readonly explanation?: string | null;
    readonly selected?: readonly string[];
    readonly facets?: readonly {
      readonly facet: string;
      readonly status: LessonSourcePack["coverage"]["facets"][number]["status"];
      readonly passages?: readonly string[];
    }[];
  } = {},
): LessonSourcePack {
  return {
    schema_version: 1,
    id: PACK_ID,
    version: 2,
    activity_id: ACTIVITY_ID,
    objective_id: OBJECTIVE_ID,
    objective_version: 4,
    selected_snapshot_ids: [...(options.selected ?? [DOC_SOURCE_ID, RESEARCH_SOURCE_ID])],
    coverage: {
      schema_version: 1,
      facets: [
        {
          schema_version: 1,
          facet: FIRST_FACET,
          status: "covered",
          passage_ids: ["passage:synthetic-01"],
        },
        {
          schema_version: 1,
          facet: SECOND_FACET,
          status: "partial",
          passage_ids: ["passage:synthetic-02"],
        },
      ],
      unresolved_questions: [],
      version_conflicts: [],
    },
    policy_version: "synthetic-policy-v1",
    reasons: [...(options.reasons ?? [])],
    research_run_ids: [RUN_ID],
    status: options.status ?? "ready",
    unresolved_facets: [...(options.unresolved ?? [])],
    user_exclusions: [PRIVATE_SOURCE_ID],
    explanation: options.explanation ?? null,
  };
}

/**
 * Builds one bounded research run.
 * @param overrides Members to replace in the synthetic default.
 * @returns The research run document.
 */
function researchRun(overrides: Partial<ResearchRun> = {}): ResearchRun {
  return {
    schema_version: 1,
    id: RUN_ID,
    objective_id: OBJECTIVE_ID,
    objective_version: 4,
    provider: "synthetic-search-provider",
    public_scope: "synthetic public scope",
    queries: ["synthetic query one", "synthetic query two"],
    error_states: [],
    budget: {
      schema_version: 1,
      max_queries: 3,
      max_missing_topics: 3,
      max_fetched_sources: 5,
      max_results_per_query: 10,
      max_extracted_bytes_per_source: 2_097_152,
      max_fetch_seconds: 30,
    },
    usage: {
      schema_version: 1,
      unknown: false,
      input_tokens: 1_200,
      output_tokens: 340,
      cost: "0.0042",
    },
    coverage_before: {
      schema_version: 1,
      facets: [
        { schema_version: 1, facet: FIRST_FACET, status: "partial", passage_ids: [] },
        { schema_version: 1, facet: SECOND_FACET, status: "missing", passage_ids: [] },
      ],
      unresolved_questions: [],
      version_conflicts: [],
    },
    coverage_after: {
      schema_version: 1,
      facets: [
        {
          schema_version: 1,
          facet: FIRST_FACET,
          status: "covered",
          passage_ids: ["passage:synthetic-01"],
        },
        {
          schema_version: 1,
          facet: SECOND_FACET,
          status: "partial",
          passage_ids: ["passage:synthetic-02"],
        },
      ],
      unresolved_questions: [],
      version_conflicts: [],
    },
    ...overrides,
  };
}

/**
 * Builds one pack preparation result.
 * @param options Pack, sources, research flags and the search mode.
 * @returns The preparation document the route publishes.
 */
function preparation(
  options: {
    readonly pack?: LessonSourcePack;
    readonly sources?: readonly PackSource[];
    readonly run?: ResearchRun | null;
    readonly researched?: boolean;
    readonly reused?: boolean;
    readonly searchMode?: PackPreparation["search_mode"];
  } = {},
): PackPreparation {
  const researched = options.researched ?? true;
  const run = options.run === undefined ? researchRun() : options.run;
  return {
    schema_version: 1,
    activity_id: ACTIVITY_ID,
    library_source_count: 2,
    pack: options.pack ?? lessonPack(),
    research_run: researched ? run : null,
    researched,
    reused: options.reused ?? false,
    search_mode: options.searchMode ?? "fixture",
    sources: [...(options.sources ?? [packSource()])],
  };
}

/**
 * Builds the committed revision the selection route publishes.
 * @param options Previous and produced notebook versions and the stored selection.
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
  const selected = [...(options.selected ?? [DOC_SOURCE_ID])];
  const excluded = [...(options.excluded ?? [PRIVATE_SOURCE_ID])];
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
      reason: LEARNER_REASON,
      selected_snapshot_ids: selected,
      excluded_snapshot_ids: excluded,
      active_packs: [],
    },
  };
}

/**
 * Wraps one payload in the success envelope the routes answer with.
 * @param result Payload the route publishes.
 * @returns A 200 response carrying that payload.
 */
function ok(result: unknown): Response {
  return jsonResponse(200, successBody(result));
}

/**
 * Installs one in-memory notebook server as the panel's fetch implementation.
 *
 * The shared stub table answers by method and path, but it documents no `PUT` member, and the
 * selection route is a `PUT`. Rather than change a helper another card owns, the table answers the
 * two routes it can and this wrapper answers the revision, recording all three the same way. An
 * unmatched request rejects like a dropped connection, so a panel that asks for a route the test
 * did not describe shows its failure state instead of silently receiving an answer meant for
 * another route.
 * @param answers Responses to use instead of the happy-path ones.
 * @returns The requests the panel sent, for the test's assertions.
 */
function serve(answers: Answers = {}): Recorder {
  const recorder: Recorder = { reads: [], preparations: [], revisions: [] };
  const stubs: ApiStub[] = [
    {
      path: NOTEBOOK_PATH,
      respond: (request) => {
        recorder.reads.push(request);
        return (answers.notebook ?? (() => ok(notebookDocument())))(request);
      },
    },
    {
      path: PREPARE_PATH,
      method: "POST",
      respond: (request) => {
        recorder.preparations.push(request);
        return (answers.prepare ?? (() => ok(preparation())))(request);
      },
    },
  ];
  const table = stubFetch(stubs);
  vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url !== SELECTION_PATH || (init?.method ?? "GET").toUpperCase() !== "PUT") {
      return table(input, init);
    }
    const raw = init?.body;
    recorder.revisions.push({
      url,
      method: "PUT",
      body: typeof raw === "string" ? (JSON.parse(raw) as unknown) : undefined,
      headers: new Headers(init?.headers),
    });
    return Promise.resolve(
      (answers.selection ?? (() => ok(committedSelection())))({
        url,
        method: "PUT",
        body: undefined,
        headers: new Headers(init?.headers),
      }),
    );
  });
  return recorder;
}

/**
 * Mounts the panel with the shared synthetic session.
 * @param options Session to present, or null to render the missing-session state.
 */
function renderPanel(options: { readonly session?: SessionView | null } = {}): void {
  const session = options.session === undefined ? SESSION_VIEW : options.session;
  render(
    <AppProviders>
      <SourcesPanel
        activityId={ACTIVITY_ID}
        journeyId={JOURNEY_ID}
        objectiveId={OBJECTIVE_ID}
        session={session}
      />
    </AppProviders>,
  );
}

/**
 * Waits for the notebook read to be rendered.
 * @returns A promise that resolves when the source list is on screen.
 */
async function waitForSources(): Promise<void> {
  await screen.findByRole("region", { name: "Notebook sources" });
  await waitFor(() => {
    expect(screen.getByRole("region", { name: "Notebook sources" }).textContent).not.toContain(
      "Loading the notebook sources",
    );
  });
}

/**
 * Presses the panel's explicit preparation action, whatever its current label.
 * @param panel Region the action is scoped to.
 */
function preparePack(panel: HTMLElement): void {
  const action = within(panel).queryByRole("button", { name: "Prepare the source pack" });
  if (action === null) {
    fireEvent.click(within(panel).getByRole("button", { name: "Research the pack again" }));
    return;
  }
  fireEvent.click(action);
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("SourcesPanel notebook sources", () => {
  it("lists every source the notebook returns with its published state and scope", async () => {
    serve({
      notebook: () =>
        ok(
          notebookDocument({
            selected: [DOC_SOURCE_ID],
            excluded: [PRIVATE_SOURCE_ID],
            sources: [
              notebookSource(),
              notebookSource({
                selected: false,
                excluded: true,
                available: false,
                snapshot: snapshot({
                  id: PRIVATE_SOURCE_ID,
                  title: PRIVATE_TITLE,
                  kind: "notebook_upload",
                  publisher: null,
                  visibility: "journey_private",
                  access_state: "unavailable",
                  locator: "upload:synthetic-note",
                  fetched_at: "2026-12-02T11:30:00Z",
                }),
              }),
            ],
          }),
        ),
    });
    renderPanel();
    await waitForSources();

    const panel = screen.getByRole("region", { name: "Sources for this objective" });
    const list = within(panel).getByRole("region", { name: "Notebook sources" });
    const docGroup = within(list).getByRole("group", { name: DOC_TITLE });
    const privateGroup = within(list).getByRole("group", { name: PRIVATE_TITLE });

    // Every listed source is rendered, and each one names the objective's plan pin above it.
    expect(panelText()).toContain(OBJECTIVE_ID);
    expect(panelText()).toContain(`${PLAN_ID} at version 2`);
    expect(panelText()).toContain(`notebook version ${String(NOTEBOOK_VERSION)}`);

    // The stored state, the readable state and the scope are text, not colour: the first source
    // is selected and readable, the second is excluded and unreadable.
    const docText = normalised(docGroup.textContent);
    expect(docText).toContain("selected");
    expect(docText).toContain("available");
    expect(docText).toContain("shared");
    expect(docText).toContain("Synthetic Publisher");
    expect(docText).toContain("2026-12-01T09:00:00Z");
    expect(docText).toContain("A shared source record in the captured library.");

    const privateText = normalised(privateGroup.textContent);
    expect(privateText).toContain("excluded");
    expect(privateText).toContain("unavailable");
    expect(privateText).toContain("journey_private");
    expect(privateText).toContain("no publisher was published");
    expect(privateText).toContain("notebook_upload");
    expect(privateText).toContain("2026-12-02T11:30:00Z");
    expect(privateText).toContain("A journey-private source that only this journey can read.");

    // The two states are distinguishable without colour, and the controls carry the record's state.
    expect(isChecked(within(docGroup).getByRole("radio", { name: "Included in the selection" }))).toBe(
      true,
    );
    expect(isChecked(within(privateGroup).getByRole("radio", { name: "Included in the selection" })))
      .toBe(false);
    expect(isChecked(within(privateGroup).getByRole("radio", { name: "Excluded from the selection" })))
      .toBe(true);
  });

  it("says so when the notebook lists no source", async () => {
    serve({ notebook: () => ok(notebookDocument({ sources: [], selected: [], excluded: [] })) });
    renderPanel();
    await waitForSources();

    expect(panelText()).toContain(
      "The notebook lists no source yet, so nothing is selected and nothing is excluded.",
    );
  });
});

describe("SourcesPanel pack state", () => {
  it("renders a ready pack with the absence of reasons stated explicitly", async () => {
    serve({ prepare: () => ok(preparation({ pack: lessonPack({ status: "ready" }) })) });
    renderPanel();
    await waitForSources();
    preparePack(screen.getByRole("region", { name: "Sources for this objective" }));
    await screen.findByRole("region", { name: "Source package" });

    await waitFor(() => {
      expect(panelText()).toContain("The runtime reported this pack ready");
    });
    expect(panelText()).toContain(
      "The pack carries no reason, which the runtime reports for a pack that has none to state.",
    );
    expect(panelText()).toContain("The pack lists no unresolved facet.");
    // The other two states are not asserted anywhere: a ready pack claims no gap.
    expect(panelText()).not.toContain("can be delivered only with the facets it lists as unresolved");
    expect(panelText()).not.toContain("refused to serve the lesson");
  });

  it("renders a limited pack with its own reasons and unresolved facets", async () => {
    serve({
      prepare: () =>
        ok(
          preparation({
            pack: lessonPack({
              status: "limited",
              reasons: ["Only one synthetic source evidences the objective."],
              unresolved: [SECOND_FACET],
              explanation: "The pack delivers the lesson with the second facet unresolved.",
            }),
          }),
        ),
    });
    renderPanel();
    await waitForSources();
    preparePack(screen.getByRole("region", { name: "Sources for this objective" }));

    await waitFor(() => {
      expect(panelText()).toContain(
        "The runtime reported this pack limited: the lesson can be delivered only with the facets it lists as unresolved.",
      );
    });
    expect(panelText()).toContain("Only one synthetic source evidences the objective.");
    expect(panelText()).toContain(SECOND_FACET);
    expect(panelText()).toContain(
      "The pack delivers the lesson with the second facet unresolved.",
    );
    expect(panelText()).not.toContain("The runtime reported this pack ready");
    expect(panelText()).not.toContain("refused to serve the lesson");
    expect(panelText()).not.toContain("The pack lists no unresolved facet.");
  });

  it("renders a blocked pack as a refusal the runtime made", async () => {
    serve({
      prepare: () =>
        ok(
          preparation({
            pack: lessonPack({
              status: "blocked",
              reasons: ["No accessible source covers the synthetic objective."],
              unresolved: [FIRST_FACET, SECOND_FACET],
            }),
          }),
        ),
    });
    renderPanel();
    await waitForSources();
    preparePack(screen.getByRole("region", { name: "Sources for this objective" }));

    await waitFor(() => {
      expect(panelText()).toContain(
        "The runtime reported this pack blocked and refused to serve the lesson from the material it assessed.",
      );
    });
    expect(panelText()).toContain("No accessible source covers the synthetic objective.");
    expect(panelText()).toContain(FIRST_FACET);
    expect(panelText()).not.toContain("The runtime reported this pack ready");
    expect(panelText()).not.toContain("can be delivered only with the facets it lists as unresolved");
  });
});

describe("SourcesPanel provenance", () => {
  it("names the frozen corpus, a journey-private upload and live search from published fields", async () => {
    serve({
      prepare: () =>
        ok(
          preparation({
            searchMode: "live",
            sources: [
              packSource({
                snapshot: snapshot({ id: DOC_SOURCE_ID, visibility: "shared" }),
                card: "selected",
              }),
              packSource({
                snapshot: snapshot({
                  id: PRIVATE_SOURCE_ID,
                  title: PRIVATE_TITLE,
                  kind: "notebook_upload",
                  visibility: "journey_private",
                }),
                card: "selected",
              }),
              packSource({
                snapshot: snapshot({
                  id: RESEARCH_SOURCE_ID,
                  title: "Synthetic researched page",
                  publisher: "Synthetic Research Publisher",
                  fetched_at: "2026-12-03T08:15:00Z",
                  locator: "https://example.test/researched",
                }),
                card: "live",
                authority: "secondary",
                decision: "limited",
              }),
            ],
          }),
        ),
    });
    renderPanel();
    await waitForSources();
    preparePack(screen.getByRole("region", { name: "Sources for this objective" }));

    await waitFor(() => {
      expect(panelText()).toContain("A captured shared-library source the pack selected");
    });
    const panel = screen.getByRole("region", { name: "Sources for this objective" });
    const assessed = within(panel).getByRole("region", { name: "Source package" });
    const text = normalised(assessed.textContent);

    // The three origins the contract can establish, each from the fields it publishes.
    expect(text).toContain("A captured shared-library source the pack selected; this run did not discover it.");
    expect(text).toContain("A journey-private source the pack selected; this run did not discover it.");
    expect(text).toContain("Found by this preparation's live search run.");

    // The provenance a requirement asks for travels with each source: publisher, authority, date.
    expect(text).toContain("Synthetic Publisher");
    expect(text).toContain("2026-12-01T09:00:00Z");
    expect(text).toContain("Synthetic Research Publisher");
    expect(text).toContain("2026-12-03T08:15:00Z");
    expect(text).toContain("primary");
    expect(text).toContain("secondary");
    expect(text).toContain("accepted");
    expect(text).toContain("limited");

    // The mode the preparation used is published beside the origin it explains.
    const research = within(panel).getByRole("region", { name: "Research run" });
    expect(normalised(research.textContent)).toContain(
      "the configured live search provider, within the run's budget",
    );
  });
});

describe("SourcesPanel research run", () => {
  it("reports the provider, the recorded queries and both coverage reports with their difference", async () => {
    serve({ prepare: () => ok(preparation()) });
    renderPanel();
    await waitForSources();
    preparePack(screen.getByRole("region", { name: "Sources for this objective" }));

    const panel = screen.getByRole("region", { name: "Sources for this objective" });
    const research = within(panel).getByRole("region", { name: "Research run" });
    await waitFor(() => {
      expect(normalised(research.textContent)).toContain("synthetic-search-provider");
    });
    const text = normalised(research.textContent);

    expect(text).toContain(RUN_ID);
    expect(text).toContain("synthetic public scope");
    expect(text).toContain("synthetic query one");
    expect(text).toContain("synthetic query two");
    // The queries are reported in the run's own order, as the runtime recorded them.
    expect(text.indexOf("synthetic query one")).toBeLessThan(text.indexOf("synthetic query two"));

    // Both reports are rendered with the closed state the server assigned each facet.
    expect(coverageRow(research, "Coverage before the run", FIRST_FACET)).toContain("partial");
    expect(coverageRow(research, "Coverage after the run", FIRST_FACET)).toContain("covered");
    expect(coverageRow(research, "Coverage after the run", SECOND_FACET)).toContain("partial");
    expect(text).toContain(`${FIRST_FACET}: partial to covered`);
    expect(text).toContain(`${SECOND_FACET}: missing to partial`);

    // A run that ended in no recoverable state says so instead of inventing a rationale.
    expect(text).toContain("The run reported no recoverable error state.");
  });

  it("reports the run's error states, budget and an unreported usage figure as unknown", async () => {
    serve({
      prepare: () =>
        ok(
          preparation({
            run: researchRun({
              error_states: ["budget_exhausted", "provider_unavailable"],
              usage: {
                schema_version: 1,
                unknown: true,
                input_tokens: 900,
                output_tokens: null,
                cost: null,
              },
            }),
          }),
        ),
    });
    renderPanel();
    await waitForSources();
    preparePack(screen.getByRole("region", { name: "Sources for this objective" }));

    const panel = screen.getByRole("region", { name: "Sources for this objective" });
    const research = within(panel).getByRole("region", { name: "Research run" });
    await waitFor(() => {
      expect(normalised(research.textContent)).toContain("budget_exhausted");
    });
    const text = normalised(research.textContent);

    expect(text).toContain("a query, fetch or cost budget was spent before coverage was reached");
    expect(text).toContain("a search, extraction or index provider failed");
    expect(factValue(research, "Queries allowed")).toBe("3");
    expect(factValue(research, "Wall-clock seconds per fetch")).toBe("30");
    expect(factValue(research, "Extracted bytes per source")).toBe("2097152");
    expect(factValue(research, "Input tokens")).toBe("900");
    // An unreported figure is unknown, never zero: the contract forbids the free-run reading.
    expect(factValue(research, "Output tokens")).toBe("unknown; the provider reported no figure");
    expect(factValue(research, "Cost")).toBe("unknown; the provider reported no figure");
    expect(text).toContain(
      "The run reported that at least one usage figure was not measured",
    );
    expect(text).not.toContain("Output tokens 0");
    expect(text).not.toContain("Cost 0");
  });

  it("states that a reused pack made no research run", async () => {
    serve({
      prepare: () =>
        ok(preparation({ researched: false, reused: true, searchMode: "fixture" })),
    });
    renderPanel();
    await waitForSources();
    preparePack(screen.getByRole("region", { name: "Sources for this objective" }));

    const panel = screen.getByRole("region", { name: "Sources for this objective" });
    const research = within(panel).getByRole("region", { name: "Research run" });
    await waitFor(() => {
      expect(normalised(research.textContent)).toContain("no research run");
    });
    expect(normalised(research.textContent)).toContain(
      "yes; an adequate current pack described this selection, so nothing was researched",
    );
    expect(normalised(research.textContent)).toContain(
      "the committed fixture corpus, which makes no network call",
    );
  });
});

describe("SourcesPanel selection revision", () => {
  it("sends the complete revision at the version the read returned", async () => {
    const recorder = serve({
      notebook: () =>
        ok(
          notebookDocument({
            selected: [DOC_SOURCE_ID],
            excluded: [PRIVATE_SOURCE_ID],
            sources: [
              notebookSource(),
              notebookSource({
                selected: false,
                excluded: true,
                snapshot: snapshot({
                  id: PRIVATE_SOURCE_ID,
                  title: PRIVATE_TITLE,
                  visibility: "journey_private",
                }),
              }),
            ],
          }),
        ),
    });
    renderPanel();
    await waitForSources();

    const panel = screen.getByRole("region", { name: "Sources for this objective" });
    const privateGroup = within(panel).getByRole("group", { name: PRIVATE_TITLE });
    // The learner brings the excluded source back into the selection, and states why.
    fireEvent.click(
      within(privateGroup).getByRole("radio", { name: "Included in the selection" }),
    );
    fireEvent.change(
      within(panel).getByRole("textbox", { name: "Why are you changing the selection?" }),
      { target: { value: LEARNER_REASON } },
    );
    fireEvent.click(within(panel).getByRole("button", { name: "Commit the selection" }));

    await waitFor(() => {
      expect(recorder.revisions.length).toBe(1);
    });
    const sent = recorder.revisions[0];
    if (sent === undefined) {
      throw new Error("the revision request was not recorded");
    }

    expect(sent.method).toBe("PUT");
    expect(sent.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(sent.body).toEqual({
      schema_version: 1,
      plan_id: PLAN_ID,
      plan_version: 2,
      reason: LEARNER_REASON,
      expected_notebook_version: NOTEBOOK_VERSION,
      selected_snapshot_ids: [DOC_SOURCE_ID, PRIVATE_SOURCE_ID],
      excluded_snapshot_ids: [],
    });

    await waitFor(() => {
      expect(panelText()).toContain(
        `The selection moved from notebook version ${String(NOTEBOOK_VERSION)} to ${String(NOTEBOOK_VERSION + 1)}.`,
      );
    });
    // The committed response carries no source views, so the panel repeats the read it was given.
    await waitFor(() => {
      expect(recorder.reads.length).toBeGreaterThanOrEqual(2);
    });
  });

  it("keeps the learner's draft and offers a reload when the version is stale", async () => {
    const recorder = serve({
      notebook: () =>
        ok(
          notebookDocument({
            selected: [DOC_SOURCE_ID],
            excluded: [PRIVATE_SOURCE_ID],
            sources: [
              notebookSource(),
              notebookSource({
                selected: false,
                excluded: true,
                snapshot: snapshot({ id: PRIVATE_SOURCE_ID, title: PRIVATE_TITLE }),
              }),
            ],
          }),
        ),
      selection: () =>
        jsonResponse(
          409,
          failureBody("STALE_VERSION", "The notebook changed since the version you read.", {
            retryable: true,
            details: { expected_version: NOTEBOOK_VERSION, actual_version: NOTEBOOK_VERSION + 2 },
          }),
        ),
    });
    renderPanel();
    await waitForSources();

    const panel = screen.getByRole("region", { name: "Sources for this objective" });
    const privateGroup = within(panel).getByRole("group", { name: PRIVATE_TITLE });
    fireEvent.click(
      within(privateGroup).getByRole("radio", { name: "Included in the selection" }),
    );
    fireEvent.change(
      within(panel).getByRole("textbox", { name: "Why are you changing the selection?" }),
      { target: { value: LEARNER_REASON } },
    );
    fireEvent.click(within(panel).getByRole("button", { name: "Commit the selection" }));

    await waitFor(() => {
      expect(within(panel).getByRole("alert")).toBeTruthy();
    });
    const stale = within(panel).getByRole("alert");
    const staleText = normalised(stale.textContent);
    expect(staleText).toContain("The notebook moved on from the version this selection asserted.");
    expect(staleText).toContain(`The server holds notebook version ${String(NOTEBOOK_VERSION + 2)}`);
    expect(staleText).toContain(`This selection asserted notebook version ${String(NOTEBOOK_VERSION)}`);
    expect(staleText).toContain("Your choice is kept.");
    expect(staleText).toContain(
      "This panel will not send the selection again until you reload the notebook.",
    );
    expect(staleText).toContain("The notebook changed since the version you read.");

    // The learner's draft survives the refusal, and the send is not repeated on its own.
    expect(
      isChecked(
        within(privateGroup).getByRole("radio", { name: "Included in the selection" }),
      ),
    ).toBe(true);
    expect(
      (within(panel).getByRole("textbox", {
        name: "Why are you changing the selection?",
      }) as HTMLTextAreaElement).value,
    ).toBe(LEARNER_REASON);
    expect(
      isDisabled(within(panel).getByRole("button", { name: "Commit the selection" })),
    ).toBe(true);
    fireEvent.click(within(panel).getByRole("button", { name: "Commit the selection" }));
    await waitFor(() => {
      expect(recorder.revisions.length).toBe(1);
    });

    // The explicit reload is the only way forward, and it keeps the draft the learner chose.
    fireEvent.click(within(panel).getByRole("button", { name: "Reload the notebook" }));
    await waitFor(() => {
      expect(recorder.reads.length).toBeGreaterThanOrEqual(2);
    });
    expect(recorder.revisions.length).toBe(1);
    expect(
      isChecked(
        within(privateGroup).getByRole("radio", { name: "Included in the selection" }),
      ),
    ).toBe(true);
    expect(
      (within(panel).getByRole("textbox", {
        name: "Why are you changing the selection?",
      }) as HTMLTextAreaElement).value,
    ).toBe(LEARNER_REASON);
  });

  it("offers no revision while the draft still holds the stored selection", async () => {
    const recorder = serve();
    renderPanel();
    await waitForSources();

    const panel = screen.getByRole("region", { name: "Sources for this objective" });
    expect(panelText()).toContain(
      "The draft holds the stored selection, so there is no revision to send yet.",
    );
    expect(isDisabled(within(panel).getByRole("button", { name: "Commit the selection" }))).toBe(
      true,
    );
    fireEvent.click(within(panel).getByRole("button", { name: "Commit the selection" }));
    expect(recorder.revisions.length).toBe(0);
  });

  it("keeps the draft when the revision is refused for another reason", async () => {
    serve({
      selection: () =>
        jsonResponse(
          404,
          failureBody("NOT_FOUND", "The requested record is not available.", { retryable: false }),
        ),
    });
    renderPanel();
    await waitForSources();

    const panel = screen.getByRole("region", { name: "Sources for this objective" });
    const docGroup = within(panel).getByRole("group", { name: DOC_TITLE });
    fireEvent.click(
      within(docGroup).getByRole("radio", { name: "Excluded from the selection" }),
    );
    fireEvent.change(
      within(panel).getByRole("textbox", { name: "Why are you changing the selection?" }),
      { target: { value: LEARNER_REASON } },
    );
    fireEvent.click(within(panel).getByRole("button", { name: "Commit the selection" }));

    await waitFor(() => {
      expect(within(panel).getByRole("alert")).toBeTruthy();
    });
    const failure = within(panel).getByRole("alert");
    expect(normalised(failure.textContent)).toContain("NOT_FOUND");
    expect(
      isChecked(within(docGroup).getByRole("radio", { name: "Excluded from the selection" })),
    ).toBe(true);
    expect(
      (within(panel).getByRole("textbox", {
        name: "Why are you changing the selection?",
      }) as HTMLTextAreaElement).value,
    ).toBe(LEARNER_REASON);
  });
});

describe("SourcesPanel research retry", () => {
  it("sends research_again only when the learner asks to research again", async () => {
    const recorder = serve();
    renderPanel();
    await waitForSources();

    const panel = screen.getByRole("region", { name: "Sources for this objective" });
    fireEvent.click(within(panel).getByRole("button", { name: "Prepare the source pack" }));
    await waitFor(() => {
      expect(recorder.preparations).toHaveLength(1);
    });

    // A first preparation is a resume: the body carries the plan pin and objective, no flag.
    expect(recorder.preparations[0]?.body).toEqual({
      schema_version: 1,
      plan_id: PLAN_ID,
      plan_version: 2,
      objective_id: OBJECTIVE_ID,
    });

    await waitFor(() => {
      expect(
        within(panel).getByRole("button", { name: "Research the pack again" }),
      ).toBeTruthy();
    });
    fireEvent.click(within(panel).getByRole("button", { name: "Research the pack again" }));
    await waitFor(() => {
      expect(recorder.preparations).toHaveLength(2);
    });

    // The explicit action asks the runtime for a new research run, and says so beside itself.
    expect(recorder.preparations[1]?.body).toEqual({
      schema_version: 1,
      plan_id: PLAN_ID,
      plan_version: 2,
      objective_id: OBJECTIVE_ID,
      research_again: true,
    });
    expect(panelText()).toContain("Researching again starts a new research run");
  });

  it("disables the panel and announces the pending preparation", async () => {
    const deferred = createDeferred<Response>();
    const recorder = serve({ prepare: () => deferred.promise });
    renderPanel();
    await waitForSources();

    const panel = screen.getByRole("region", { name: "Sources for this objective" });
    preparePack(panel);

    await waitFor(() => {
      expect(panelText()).toContain(
        "Preparing the source pack; the panel is waiting for the runtime.",
      );
    });
    expect(panel.getAttribute("aria-busy")).toBe("true");
    expect(isDisabled(within(panel).getByRole("button", { name: "Prepare the source pack" }))).toBe(
      true,
    );
    expect(
      isDisabled(within(panel).getByRole("radio", { name: "Included in the selection" })),
    ).toBe(true);
    expect(
      isDisabled(within(panel).getByRole("textbox", { name: "Why are you changing the selection?" })),
    ).toBe(true);

    deferred.settle(ok(preparation()));
    await waitFor(() => {
      expect(panelText()).toContain("The runtime reported this pack ready");
    });
    expect(panel.getAttribute("aria-busy")).toBe("false");
    expect(
      isDisabled(within(panel).getByRole("button", { name: "Research the pack again" })),
    ).toBe(false);
    expect(recorder.preparations.length).toBe(1);
  });

  it("leaves the displayed pack untouched when a re-preparation fails", async () => {
    const prepared = preparation({ pack: lessonPack({ status: "limited", reasons: ["Synthetic reason."], unresolved: [SECOND_FACET] }) });
    let calls = 0;
    const recorder = serve({
      prepare: () => {
        calls += 1;
        return calls === 1
          ? ok(prepared)
          : jsonResponse(
              422,
              failureBody("INVALID_DOCUMENT", "The runtime refused the request.", {
                retryable: false,
              }),
            );
      },
    });
    renderPanel();
    await waitForSources();

    const panel = screen.getByRole("region", { name: "Sources for this objective" });
    preparePack(panel);
    await waitFor(() => {
      expect(panelText()).toContain("The runtime reported this pack limited");
    });

    // The learner's draft is set before the retry, so the test can prove it survives the failure.
    fireEvent.click(
      within(panel).getByRole("radio", { name: "Excluded from the selection" }),
    );
    fireEvent.change(
      within(panel).getByRole("textbox", { name: "Why are you changing the selection?" }),
      { target: { value: LEARNER_REASON } },
    );

    preparePack(panel);
    await waitFor(() => {
      expect(within(panel).getAllByRole("alert").length).toBe(1);
    });

    // The displayed pack is the one the runtime returned, and the failure is announced beside it.
    expect(panelText()).toContain("The runtime reported this pack limited");
    expect(panelText()).toContain("Synthetic reason.");
    expect(normalised(within(panel).getByRole("alert").textContent)).toContain(
      "The source pack could not be prepared",
    );
    // The selection the learner was editing is untouched too: a failed retry writes nothing.
    expect(
      isChecked(within(panel).getByRole("radio", { name: "Excluded from the selection" })),
    ).toBe(true);
    expect(
      (within(panel).getByRole("textbox", {
        name: "Why are you changing the selection?",
      }) as HTMLTextAreaElement).value,
    ).toBe(LEARNER_REASON);
    expect(recorder.preparations.length).toBe(2);
  });
});

describe("SourcesPanel unavailable states", () => {
  it("announces that no session is presented and reads nothing", async () => {
    const recorder = serve();
    renderPanel({ session: null });

    const panel = screen.getByRole("region", { name: "Sources for this objective" });
    expect(normalised(panel.querySelector('[role="status"]')?.textContent)).toContain(
      "No session is presented, so this panel reads no notebook and prepares no pack.",
    );
    expect(within(panel).queryByRole("region", { name: "Notebook sources" })).toBeNull();
    expect(recorder.reads.length).toBe(0);
    expect(recorder.preparations.length).toBe(0);
    expect(recorder.revisions.length).toBe(0);
  });

  it("announces a journey the session cannot see", async () => {
    serve({
      notebook: () =>
        jsonResponse(
          404,
          failureBody("NOT_FOUND", "The requested record is not available.", { retryable: false }),
        ),
    });
    renderPanel();
    await waitForSources();

    const panel = screen.getByRole("region", { name: "Sources for this objective" });
    const failure = within(panel).getByRole("alert");
    const text = normalised(failure.textContent);
    expect(text).toContain("The notebook could not be read");
    expect(text).toContain("NOT_FOUND");
    expect(text).toContain("The requested record is not available.");
    expect(text).toContain("repeating this request unchanged will not succeed");
    expect(within(panel).getByRole("button", { name: "Read the notebook again" })).toBeTruthy();
  });

  it("announces a response the client cannot read", async () => {
    serve({ notebook: () => jsonResponse(200, { status: "something else", result: 1 }) });
    renderPanel();
    await waitForSources();

    const panel = screen.getByRole("region", { name: "Sources for this objective" });
    const text = normalised(within(panel).getByRole("alert").textContent);
    expect(text).toContain("The notebook could not be read");
    expect(text).toContain("INTERNAL");
    expect(text).toContain("The server returned a response this client cannot read.");
  });
});

describe("SourcesPanel scope and accessibility", () => {
  it("requests nothing but the notebook read, the preparation and the revision", async () => {
    const recorder = serve();
    renderPanel();
    await waitForSources();
    preparePack(screen.getByRole("region", { name: "Sources for this objective" }));
    await waitFor(() => {
      expect(recorder.preparations.length).toBe(1);
    });

    // Four routes are mounted for this panel's card; the panel reaches exactly these three.
    expect(recorder.reads.length).toBe(1);
    expect(recorder.preparations.length).toBe(1);
    expect(recorder.revisions.length).toBe(0);
    expect(recorder.reads[0]?.url).toBe(NOTEBOOK_PATH);
    expect(recorder.preparations[0]?.url).toBe(PREPARE_PATH);
  });

  it("gives the panel one heading level and a labelled native control for every choice", async () => {
    serve();
    renderPanel();
    await waitForSources();

    const panel = screen.getByRole("region", { name: "Sources for this objective" });
    expect(within(panel).getAllByRole("heading", { level: 2 }).length).toBe(1);
    expect(within(panel).getAllByRole("heading", { level: 3 }).length).toBe(4);
    expect(within(panel).queryAllByRole("heading", { level: 4 }).length).toBe(0);

    // Every choice is a native radio with its own accessible name, and every action a button.
    const selected = within(panel).getByRole("radio", { name: "Included in the selection" });
    const excluded = within(panel).getByRole("radio", { name: "Excluded from the selection" });
    expect(selected instanceof HTMLInputElement).toBe(true);
    expect(excluded instanceof HTMLInputElement).toBe(true);
    const reason = within(panel).getByRole("textbox", {
      name: "Why are you changing the selection?",
    });
    expect(reason instanceof HTMLTextAreaElement).toBe(true);
    const submit = within(panel).getByRole("button", { name: "Commit the selection" });
    expect(submit instanceof HTMLButtonElement).toBe(true);

    // Focus can land on each control, which is what makes them keyboard operable. The commit
    // control is disabled until the draft is a real revision, and a disabled control takes no
    // focus, so the learner's change and reason are made first.
    selected.focus();
    expect(document.activeElement).toBe(selected);
    reason.focus();
    expect(document.activeElement).toBe(reason);
    fireEvent.click(excluded);
    fireEvent.change(reason, { target: { value: LEARNER_REASON } });
    expect(isDisabled(submit)).toBe(false);
    submit.focus();
    expect(document.activeElement).toBe(submit);
    const prepare = within(panel).getByRole("button", { name: "Prepare the source pack" });
    prepare.focus();
    expect(document.activeElement).toBe(prepare);
  });
});
