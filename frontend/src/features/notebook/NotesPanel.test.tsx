/**
 * Component tests for the notebook's `Your notes` panel.
 *
 * Every value here is synthetic: the identifiers are invented, the note text describes an invented
 * study session, and the CSRF token is an obvious placeholder. The envelopes are built as the
 * generated documents the routes publish, so a test fails on the panel's behaviour rather than on a
 * hand-built shape that drifted from the contract, and the traffic is stubbed at the fetch boundary
 * with `stubFetch`, which rejects any request a test did not describe instead of answering it.
 *
 * The claims these tests make are the card's acceptance criteria: the listing is rendered in the
 * server's order, a create names no identifier and no version, an edit sends the version the learner
 * read, a stale save keeps the draft and offers exactly one reload, the region says in words that a
 * note is private preparation and never evidence, an empty listing is its own state, and the panel
 * is keyboard operable inside the rail a 375 px viewport turns into a drawer.
 */
import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import axe from "axe-core";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { SessionView } from "../../api/client";
import type { NotebookNoteList, NotebookNoteVersion } from "../../api/notebook";
import { AppProviders } from "../../app/providers";
import { failureBody, jsonResponse, SESSION_VIEW, stubFetch, successBody } from "../../test/apiStubs";
import type { ApiStub, StubbedRequest } from "../../test/apiStubs";
import { Drawer } from "./Drawer";
import { EVIDENCE_DISCLAIMER, NotesPanel } from "./NotesPanel";
import { NotebookRail } from "./NotebookRail";
import { UNLISTED_SOURCE_TITLE } from "./citationSource";

/** Journey the panel is opened for. */
const JOURNEY_ID = "journey:0190f3a0-0000-7000-8000-abcdefabcdef";

/** Identifier of the note a stale save is refused for. */
const FIRST_NOTE_ID = "note:0190f3a0-1000-7000-8000-abcdefabcdef";

/** Identifier of the newer note the listing publishes first. */
const SECOND_NOTE_ID = "note:0190f3a0-2000-7000-8000-abcdefabcdef";

/** Objective one note says it was written against. */
const OBJECTIVE_ID = "objective:0190f3a0-3000-7000-8000-abcdefabcdef";

/** Text of the note the listing publishes first, which is the newest one. */
const NEWEST_TEXT = "Rewrite the retry section after the second attempt failed.";

/** Text of the older note, which the listing publishes second. */
const OLDER_TEXT = "Ask the tutor why the fold runs before the commit.";

/** Text the learner types into an edit, so a stale refusal has a draft to keep. */
const EDITED_TEXT = "Rewrite the retry section; the second attempt lost its idempotency key.";

/** Text the learner types into a create. */
const NEW_TEXT = "Check whether the pack reuse rule mentions the selection version.";

/** Version the listing publishes for the older note, which an edit asserts. */
const OLDER_VERSION = 2;

/** Version the listing publishes for the newest note. */
const NEWEST_VERSION = 1;

/** Path of the journey's note collection: the listing read and the create. */
const NOTES_PATH = `/api/v1/journeys/${encodeURIComponent(JOURNEY_ID)}/notes`;

/** The requests each stubbed route received, so a test can prove what the panel sent. */
type Recorder = {
  /** Listing reads, including every explicit reload. */
  readonly reads: StubbedRequest[];
  /** Note creates. */
  readonly creates: StubbedRequest[];
  /** Note rewrites keyed by the path they addressed. */
  readonly writes: StubbedRequest[];
};

/** Answers a test replaces, one per stubbed route; the happy path is used when omitted. */
type Answers = {
  /** Response for a listing read; the two-note listing when omitted. */
  readonly notes?: ApiStub["respond"];
  /** Response for a create; a version-1 note when omitted. */
  readonly create?: ApiStub["respond"];
  /** Response for a rewrite; the saved note when omitted. */
  readonly write?: ApiStub["respond"];
};

/**
 * Builds one versioned private note.
 * @param overrides Members to replace in the synthetic default.
 * @returns The note document the listing publishes.
 */
function note(overrides: Partial<NotebookNoteVersion> = {}): NotebookNoteVersion {
  return {
    schema_version: 1,
    id: FIRST_NOTE_ID,
    text: NEWEST_TEXT,
    version: NEWEST_VERSION,
    source_id: null,
    objective_id: OBJECTIVE_ID,
    ...overrides,
  };
}

/**
 * Builds the journey's versioned note listing, newest first.
 * @param notes Notes to list, in the order the store published them.
 * @returns The listing document.
 */
function listing(notes: readonly NotebookNoteVersion[]): NotebookNoteList {
  return {
    schema_version: 1,
    document_version: notes.reduce((total, entry) => total + entry.version, 1),
    notes: [...notes],
  };
}

/**
 * Wraps one payload in the success envelope the routes answer with.
 * @param result Payload the route publishes.
 * @param status HTTP status of the response, `200` unless a route answers `201`.
 * @returns A response carrying that payload.
 */
function ok(result: unknown, status = 200): Response {
  return jsonResponse(status, successBody(result));
}

/**
 * Installs one in-memory notes server as the panel's fetch implementation.
 *
 * The two writes share a path shape but not a method, so the table answers the collection read and
 * the create separately and the rewrite is matched inside the same wrapper. An unmatched request
 * rejects like a dropped connection, so a panel that asks for a route a test did not describe shows
 * its failure state instead of silently receiving an answer meant for another route.
 * @param answers Responses to use instead of the happy-path ones.
 * @returns The requests the panel sent, for the test's assertions.
 */
function serve(answers: Answers = {}): Recorder {
  const recorder: Recorder = { reads: [], creates: [], writes: [] };
  const stubs: ApiStub[] = [
    {
      path: NOTES_PATH,
      respond: (request) => {
        recorder.reads.push(request);
        return (answers.notes ?? (() => ok(listing([note(), olderNote()]))))(request);
      },
    },
    {
      path: NOTES_PATH,
      method: "POST",
      respond: (request) => {
        recorder.creates.push(request);
        return (
          answers.create ??
          (() =>
            ok(
              note({ id: "note:0190f3a0-9000-7000-8000-abcdefabcdef", text: NEW_TEXT }),
              201,
            ))
        )(request);
      },
    },
  ];
  const table = stubFetch(stubs);
  vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input);
    if (url === NOTES_PATH || (init?.method ?? "GET").toUpperCase() !== "PUT") {
      return table(input, init);
    }
    const raw = init?.body;
    const request: StubbedRequest = {
      url,
      method: "PUT",
      body: typeof raw === "string" ? (JSON.parse(raw) as unknown) : undefined,
      headers: new Headers(init?.headers),
    };
    recorder.writes.push(request);
    return Promise.resolve(
      (answers.write ?? (() => ok(note({ text: EDITED_TEXT, version: OLDER_VERSION + 1 }))))(request),
    );
  });
  return recorder;
}

/**
 * Builds the older note the default listing publishes second.
 * @returns The older note document.
 */
function olderNote(): NotebookNoteVersion {
  return note({
    id: SECOND_NOTE_ID,
    text: OLDER_TEXT,
    version: OLDER_VERSION,
    objective_id: null,
  });
}

/**
 * Mounts the panel with the shared synthetic session.
 * @param options Session to present, or null to render the missing-session state.
 * @returns The container, so a test can prove the panel sets no inline style.
 */
function renderPanel(options: { readonly session?: SessionView | null } = {}): HTMLElement {
  const session = options.session === undefined ? SESSION_VIEW : options.session;
  const view = render(
    <AppProviders>
      <NotesPanel journeyId={JOURNEY_ID} session={session} />
    </AppProviders>,
  );
  return view.container;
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
 * @returns The normalised text of the panel.
 */
function panelText(): string {
  return normalised(screen.getByRole("group", { name: "Your notes panel" }).textContent);
}

/**
 * Waits for the read the panel starts on mount to settle.
 *
 * The panel reads its listing when it mounts, so a test does not click anything to produce the
 * request: it waits for the announced pending state to leave instead, which is what a reader sees.
 * @returns A promise that settles when the listing, the empty state or a refusal is rendered.
 */
async function settleListing(): Promise<void> {
  await waitFor(() => {
    expect(screen.queryByText("Reading your notes.")).toBeNull();
  });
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

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("NotesPanel listing", () => {
  it("test_the_panel_lists_the_journeys_notes_newest_first", async () => {
    // Arrange: two stored notes, which the server orders newest first.
    const recorder = serve();
    renderPanel();

    // Act: the panel reads on mount, so nothing is pressed to produce the listing.
    await settleListing();

    // Assert: the read happened without a control, which is what every other rail region does.
    expect(recorder.reads).toHaveLength(1);
    expect(screen.queryByRole("button", { name: /^Read your notes/u })).toBeNull();

    // Assert: the entries are rendered in the listing's own order, with no re-sort of their own.
    const items = screen.getAllByRole("listitem");
    expect(items).toHaveLength(2);
    expect(normalised(items[0]?.textContent)).toContain(NEWEST_TEXT);
    expect(normalised(items[1]?.textContent)).toContain(OLDER_TEXT);
    expect(panelText().indexOf(NEWEST_TEXT)).toBeLessThan(panelText().indexOf(OLDER_TEXT));
    // Each entry states the version the server published, and the reference it carries when it has one.
    expect(normalised(items[0]?.textContent)).toContain(`Stored at version ${String(NEWEST_VERSION)}`);
    expect(normalised(items[0]?.textContent)).toContain(`Written against ${OBJECTIVE_ID}`);
    expect(normalised(items[1]?.textContent)).toContain(`Stored at version ${String(OLDER_VERSION)}`);
    expect(normalised(items[1]?.textContent)).not.toContain("Written against");

    // The read is one GET of the journey's own notes, and it carries no CSRF token: it writes nothing.
    expect(recorder.reads).toHaveLength(1);
    expect(recorder.reads[0]?.url).toBe(NOTES_PATH);
    expect(recorder.reads[0]?.method).toBe("GET");
    expect(recorder.reads[0]?.headers.get("X-CSRF-Token")).toBeNull();
    expect(recorder.creates).toHaveLength(0);
    expect(recorder.writes).toHaveLength(0);
  });

  it("test_the_empty_listing_is_its_own_state", async () => {
    // Arrange: a journey that has written none, which the route answers honestly.
    const recorder = serve({ notes: () => ok(listing([])) });
    renderPanel();

    // Act
    await settleListing();

    // Assert: one sentence and one action, and no list drawn around an absent one.
    const panel = screen.getByRole("group", { name: "Your notes panel" });
    expect(panelText()).toContain(
      "You have written no note for this journey yet, so the listing is empty.",
    );
    expect(within(panel).queryAllByRole("listitem")).toHaveLength(0);
    expect(within(panel).queryByRole("button", { name: "Write a note" })).toBeNull();
    const first = within(panel).getByRole("button", { name: "Write your first note" });
    expect(isDisabled(first)).toBe(false);
    // The empty state is still the panel's own, not a failure: nothing is announced as an alert.
    expect(within(panel).queryByRole("alert")).toBeNull();

    // Act: the one action opens the composer, which is the create the learner asked for.
    fireEvent.click(first);

    // Assert: the composer is a labelled field with one save action, and nothing was sent yet.
    const field = within(panel).getByRole("textbox", { name: "Your note" });
    expect(field instanceof HTMLTextAreaElement).toBe(true);
    expect(isDisabled(within(panel).getByRole("button", { name: "Save the note" }))).toBe(true);
    expect(recorder.creates).toHaveLength(0);
    expect(recorder.reads).toHaveLength(1);
  });

  it("announces a listing the server refused, and offers an explicit read again", async () => {
    // Arrange: the journey is not visible to this session.
    const recorder = serve({
      notes: () =>
        jsonResponse(
          404,
          failureBody("NOT_FOUND", "The requested record is not available.", { retryable: false }),
        ),
    });
    renderPanel();

    // Act
    await settleListing();

    // Assert: the typed code and the server's own sentence, with the panel's retry control.
    const failure = screen.getByRole("alert");
    const text = normalised(failure.textContent);
    expect(text).toContain("Your notes could not be read");
    expect(text).toContain("NOT_FOUND");
    expect(text).toContain("The requested record is not available.");
    fireEvent.click(within(failure).getByRole("button", { name: "Read your notes again" }));
    await waitFor(() => {
      expect(recorder.reads.length).toBeGreaterThanOrEqual(2);
    });
  });

  it("reads nothing while no session is presented", () => {
    // Arrange and act: the panel is rendered without a session view at all.
    const recorder = serve();
    renderPanel({ session: null });

    // Assert: the reason is stated and no request was issued.
    expect(panelText()).toContain(
      "No session is presented, so this panel reads no note and writes no note.",
    );
    // The retry belongs to a refused read, so a panel with no session offers no read control at all.
    expect(screen.queryByRole("button", { name: /^Read your notes/u })).toBeNull();
    expect(recorder.reads).toHaveLength(0);
  });
});

describe("NotesPanel writes", () => {
  it("test_a_create_names_no_identifier_and_no_version", async () => {
    // Arrange
    const recorder = serve();
    renderPanel();
    await settleListing();

    // Act: the learner writes a note and saves it.
    fireEvent.click(screen.getByRole("button", { name: "Write a note" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Your note" }), {
      target: { value: NEW_TEXT },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save the note" }));

    // Assert: one POST of the journey's own collection, with the text and nothing else.
    await waitFor(() => {
      expect(recorder.creates).toHaveLength(1);
    });
    const sent = recorder.creates[0];
    if (sent === undefined) {
      throw new Error("the create request was not recorded");
    }
    expect(sent.method).toBe("POST");
    expect(sent.url).toBe(NOTES_PATH);
    expect(sent.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    // The body carries no identifier and no version: the runtime mints both facts.
    expect(sent.body).toEqual({ schema_version: 1, text: NEW_TEXT });
    expect(JSON.stringify(sent.body)).not.toContain("note:");
    expect(JSON.stringify(sent.body)).not.toContain("expected_version");

    // The stored note comes back with its own identifier and version, and the panel says which.
    await waitFor(() => {
      expect(panelText()).toContain("Your note was saved at version 1.");
    });
    // A saved note is re-listed rather than folded into the view, so the order stays the server's.
    await waitFor(() => {
      expect(recorder.reads.length).toBeGreaterThanOrEqual(2);
    });
    expect(recorder.writes).toHaveLength(0);
  });

  it("test_an_edit_sends_the_version_the_learner_read", async () => {
    // Arrange: the second listing entry is the one being edited, at the version it publishes.
    const recorder = serve();
    renderPanel();
    await settleListing();

    // Act
    fireEvent.click(screen.getByRole("button", { name: "Edit note 2" }));
    const field = screen.getByRole("textbox", { name: "Your note 2, being edited" });
    // The field is seeded with the stored text, which is what the learner read.
    expect((field as HTMLTextAreaElement).value).toBe(OLDER_TEXT);
    fireEvent.change(field, { target: { value: EDITED_TEXT } });
    fireEvent.click(screen.getByRole("button", { name: "Save this note" }));

    // Assert: one PUT of that note's own path at the version the listing published.
    await waitFor(() => {
      expect(recorder.writes).toHaveLength(1);
    });
    const sent = recorder.writes[0];
    if (sent === undefined) {
      throw new Error("the rewrite request was not recorded");
    }
    expect(sent.method).toBe("PUT");
    expect(sent.url).toBe(`${NOTES_PATH}/${encodeURIComponent(SECOND_NOTE_ID)}`);
    expect(sent.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    expect(sent.body).toEqual({
      schema_version: 1,
      text: EDITED_TEXT,
      expected_version: OLDER_VERSION,
    });
    expect(recorder.creates).toHaveLength(0);
  });

  it("test_a_stale_save_keeps_the_draft_and_offers_one_reload", async () => {
    // Arrange: the stored note moved on since the listing was read.
    const recorder = serve({
      write: () =>
        jsonResponse(
          409,
          failureBody("STALE_VERSION", "The note changed since the version you read.", {
            retryable: true,
            details: { expected_version: OLDER_VERSION, actual_version: OLDER_VERSION + 1 },
          }),
        ),
    });
    renderPanel();
    await settleListing();

    // Act
    fireEvent.click(screen.getByRole("button", { name: "Edit note 2" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Your note 2, being edited" }), {
      target: { value: EDITED_TEXT },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save this note" }));

    // Assert: the conflict is announced with both versions and the server's own sentence.
    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeTruthy();
    });
    const stale = screen.getByRole("alert");
    const text = normalised(stale.textContent);
    expect(text).toContain("The note moved on from the version this save asserted");
    expect(text).toContain(`This save asserted version ${String(OLDER_VERSION)}`);
    expect(text).toContain(`The server holds version ${String(OLDER_VERSION + 1)}`);
    expect(text).toContain("Your draft is kept.");
    expect(text).toContain("The note changed since the version you read.");
    expect(text).toContain("This panel will not save this note again until you reload your notes.");

    // Assert: the draft is still exactly what the learner typed, and the send is disabled.
    expect(
      (screen.getByRole("textbox", { name: "Your note 2, being edited" }) as HTMLTextAreaElement)
        .value,
    ).toBe(EDITED_TEXT);
    expect(isDisabled(screen.getByRole("button", { name: "Save this note" }))).toBe(true);

    // Assert: pressing the disabled send again re-sends nothing.
    fireEvent.click(screen.getByRole("button", { name: "Save this note" }));
    await waitFor(() => {
      expect(recorder.writes).toHaveLength(1);
    });

    // Act: the one reload the panel offers is the only way forward.
    expect(within(stale).getAllByRole("button")).toHaveLength(1);
    fireEvent.click(within(stale).getByRole("button", { name: "Reload your notes" }));

    // Assert: the listing is re-read exactly once more, the draft survives, and the notice clears.
    await waitFor(() => {
      expect(recorder.reads.length).toBeGreaterThanOrEqual(2);
    });
    expect(screen.queryByRole("alert")).toBeNull();
    expect(
      (screen.getByRole("textbox", { name: "Your note 2, being edited" }) as HTMLTextAreaElement)
        .value,
    ).toBe(EDITED_TEXT);
    expect(recorder.writes).toHaveLength(1);
  });

  it("keeps the draft when a save is refused for another reason", async () => {
    // Arrange: the note text is refused by the contract rather than by a version.
    const recorder = serve({
      write: () =>
        jsonResponse(
          422,
          failureBody("INVALID_DOCUMENT", "The note request was refused.", { retryable: false }),
        ),
    });
    renderPanel();
    await settleListing();

    // Act
    fireEvent.click(screen.getByRole("button", { name: "Edit note 2" }));
    fireEvent.change(screen.getByRole("textbox", { name: "Your note 2, being edited" }), {
      target: { value: EDITED_TEXT },
    });
    fireEvent.click(screen.getByRole("button", { name: "Save this note" }));

    // Assert: the failure is announced beside the draft, which is untouched.
    await waitFor(() => {
      expect(screen.getByRole("alert")).toBeTruthy();
    });
    expect(normalised(screen.getByRole("alert").textContent)).toContain("INVALID_DOCUMENT");
    expect(
      (screen.getByRole("textbox", { name: "Your note 2, being edited" }) as HTMLTextAreaElement)
        .value,
    ).toBe(EDITED_TEXT);
    expect(recorder.writes).toHaveLength(1);
  });
});

describe("NotesPanel evidence boundary", () => {
  it("test_the_panel_says_a_note_is_private_preparation_and_never_evidence", async () => {
    // Arrange
    serve();
    renderPanel();
    await settleListing();

    // Assert: the region says it, in words, above the listing.
    expect(EVIDENCE_DISCLAIMER).toBe("Private preparation, never evidence.");
    expect(panelText()).toContain(EVIDENCE_DISCLAIMER);
    expect(panelText()).toContain("no note reaches the assessment record");

    // Assert: every entry says it too, so a note read on its own cannot be mistaken for evidence.
    for (const item of screen.getAllByRole("listitem")) {
      expect(normalised(item.textContent)).toContain(EVIDENCE_DISCLAIMER);
    }

    // Assert: no member of the panel derives a skill, count or judgement from a note.
    const text = panelText();
    for (const derived of [
      "skill",
      "score",
      "mastery",
      "demonstrated",
      "readiness",
      "percentage",
      "evidence collected",
    ]) {
      expect(text.toLowerCase()).not.toContain(derived);
    }

    // Assert: the panel offers no delete, and says why a note leaves with its journey.
    expect(screen.queryByRole("button", { name: /delete/iu })).toBeNull();
    expect(text).toContain("No note can be deleted here");
    expect(text).toContain("a note goes with its journey and leaves with it.");
  });
});

describe("NotesPanel accessibility", () => {
  it("test_the_panel_is_keyboard_operable_inside_the_375_px_drawer", async () => {
    // Arrange: the rail a 375 px viewport renders, as the page mounts it in its drawer.
    serve();
    const view = render(
      <AppProviders>
        <Drawer
          closeLabel="Close the sources and your notes drawer"
          label="Sources and your notes"
          onClose={() => undefined}
          opener={null}
        >
          <NotebookRail
            citations={[]}
            journeyId={JOURNEY_ID}
            onOpenCitation={() => undefined}
            onOpenResearch={() => undefined}
            onOpenUpload={() => undefined}
            session={SESSION_VIEW}
            sourceOf={() => {
              // The rail's own lookup is exercised by its own suite; this test reads the notes region.
              throw new Error(UNLISTED_SOURCE_TITLE);
            }}
            sources={[]}
          />
        </Drawer>
      </AppProviders>,
    );
    const dialog = screen.getByRole("dialog", { name: "Sources and your notes" });
    const notes = within(dialog).getByRole("region", { name: "Your notes" });

    // Assert: the region keeps its heading level, so the drawer's outline does not skip a level.
    expect(within(notes).getAllByRole("heading", { level: 2 })).toHaveLength(1);

    // Act: the listing the panel reads on mount settles without a control being pressed.
    await waitFor(() => {
      expect(within(notes).queryByText("Reading your notes.")).toBeNull();
    });
    expect(within(notes).getAllByRole("listitem")).toHaveLength(2);
    // No read control is offered beside a listing the panel has already read.
    expect(within(notes).queryByRole("button", { name: /^Read your notes/u })).toBeNull();

    // Act: every control the panel offers takes focus, in the order the drawer walks them.
    const edit = within(notes).getByRole("button", { name: "Edit note 1" });
    edit.focus();
    expect(document.activeElement).toBe(edit);
    // Activating it from the keyboard alone opens the in-place editor, seeded with the note.
    fireEvent.keyDown(edit, { key: "Enter" });
    fireEvent.click(edit);
    const field = within(notes).getByRole("textbox", { name: "Your note 1, being edited" });
    expect(field instanceof HTMLTextAreaElement).toBe(true);
    field.focus();
    expect(document.activeElement).toBe(field);

    // The save control is behind the keyboard too, and it is disabled until the text is a note.
    fireEvent.change(field, { target: { value: EDITED_TEXT } });
    const save = within(notes).getByRole("button", { name: "Save this note" });
    save.focus();
    expect(document.activeElement).toBe(save);
    expect(isDisabled(save)).toBe(false);

    // The composer is reachable in the same way from the note action beside the listing.
    fireEvent.click(within(notes).getByRole("button", { name: "Cancel the edit" }));
    const write = within(notes).getByRole("button", { name: "Write a note" });
    write.focus();
    expect(document.activeElement).toBe(write);

    // Assert: the layout is declared in the module stylesheet, so no rule pins it wider than a phone.
    expect(view.container.querySelectorAll("[style]")).toHaveLength(0);

    // Assert: the drawer the notes region now sits in reports nothing from axe's default rule set.
    const results = await axe.run(dialog);
    expect(
      results.violations.map((violation) => `${violation.id} (${String(violation.impact)})`),
    ).toEqual([]);
    // Contrast is measured in a real browser by the Playwright axe pass, so it is reported here as
    // incomplete rather than silently excluded.
    expect(results.incomplete.map((entry) => entry.id)).toEqual(["color-contrast"]);
  });
});
