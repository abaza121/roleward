import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { AppProviders } from "../../app/providers";
import {
  failureBody,
  jsonResponse,
  SESSION_VIEW,
  successBody,
} from "../../test/apiStubs";
import type { StubbedRequest } from "../../test/apiStubs";
import { SessionProvider } from "../auth/SessionProvider";
import { SkillsStep } from "./SkillsStep";
import type { DraftSkill } from "./onboardingDraft";
import { SELF_REPORTED_LEVELS } from "./onboardingDraft";

/*
 * Behavioural tests for the skills and experience step in isolation.
 *
 * The rail's own tests walk all five steps and prove that the step fits the rail. These tests are
 * deeper by design: they mount the step alone over the house fetch seam and prove the card's
 * acceptance — the self-report labelling, the closed vocabulary, the search, the keyboard model, the
 * duplicate refusal, the version the save asserts, the two refusals, the absent profile, the
 * device-local experience note and the absence of either a Save control or an evidence claim.
 *
 * Every fixture is synthetic: the address uses the reserved `.test` domain, the token is an obvious
 * placeholder, and the reviewed catalogue is four invented skills with invented definitions. Nothing
 * here describes a real person, employer or skill taxonomy.
 */

/** Path of the owner-scoped profile route the step reads and writes. */
const PROFILE_PATH = "/api/v1/skill-profile";

/** One accepted catalogue entry with a definition nothing else in the catalogue shares. */
type CatalogFixture = {
  schema_version: 1;
  id: string;
  label: string;
  definition: string;
  domain: string;
  applicability: string | null;
  status: "accepted" | "proposed" | "pending_review" | "rejected";
};

/**
 * The synthetic reviewed catalogue.
 *
 * `TypeScript`'s definition contains the word `typed` and `Automated testing`'s contains `without a
 * person`, so a definition-only search can be proved against a query that appears in neither label.
 * The fourth entry is not accepted, which is how the picker's review rule is proved.
 */
const CATALOG: readonly CatalogFixture[] = [
  {
    schema_version: 1,
    id: "skill:typescript",
    label: "TypeScript",
    definition: "A typed language that compiles to JavaScript.",
    domain: "web",
    applicability: null,
    status: "accepted",
  },
  {
    schema_version: 1,
    id: "skill:sqlite",
    label: "SQLite",
    definition: "A file-backed relational database with SQL.",
    domain: "data",
    applicability: null,
    status: "accepted",
  },
  {
    schema_version: 1,
    id: "skill:testing",
    label: "Automated testing",
    definition: "Writing checks that run without a person.",
    domain: "engineering",
    applicability: null,
    status: "accepted",
  },
  {
    schema_version: 1,
    id: "skill:unreviewed",
    label: "An unreviewed entry",
    definition: "Not accepted yet, so it may not be chosen.",
    domain: "web",
    applicability: null,
    status: "proposed",
  },
];

/** The profile version the read answers with; `version` is what a save must assert. */
const STORED_PROFILE = {
  schema_version: 1,
  version: 7,
  skills: [],
  corrections: [],
  updated_at: "2026-12-04T10:14:00Z",
};

/** Bumped version the default write answers with, so a test can distinguish read from write. */
const WRITTEN_VERSION = STORED_PROFILE.version + 1;

/** Longest reference the device draft stores, restated so a test can prove the bound. */
const REFERENCE_LIMIT = 120;

/** One stubbed answer in the step's own fetch table. */
type StepStub = {
  /** Path below the API base. */
  path: string;
  /** Method this answer belongs to; `GET` when omitted. */
  method?: string;
  /** Builds the response for one matched request. */
  respond(request: StubbedRequest): Response;
};

/**
 * Builds a fetch implementation from a table of method-and-path answers.
 *
 * The house stub in `apiStubs` narrows its method vocabulary to the routes its own pages call, and
 * this step writes the profile with `PUT`, so the table is built here. An unmatched request rejects
 * like a dropped connection, which makes a step asking for a route the test did not describe show its
 * failure state rather than silently receiving another route's answer.
 * @param stubs Answers to match in order; the first matching method and path wins.
 * @returns A fetch implementation the test installs with `vi.stubGlobal`.
 */
function stubStepFetch(stubs: readonly StepStub[]): typeof fetch {
  return (input, init) => {
    const url = String(input);
    const method = (init?.method ?? "GET").toUpperCase();
    const match = stubs.find((stub) => stub.path === url && (stub.method ?? "GET") === method);
    if (match === undefined) {
      return Promise.reject(new Error(`unexpected request ${method} ${url}`));
    }
    const rawBody = init?.body;
    return Promise.resolve(
      match.respond({
        url,
        method,
        body: typeof rawBody === "string" ? JSON.parse(rawBody) : undefined,
        headers: new Headers(init?.headers),
      }),
    );
  };
}

/** The in-memory server the step's two requests are answered from and recorded into. */
type StepServer = {
  /** Every request the step sent, in order. */
  requests: StubbedRequest[];
  /** Answer of the profile read; the stored version by default. */
  read: () => Response;
  /** Answer of the profile write; a bumped version by default. */
  write: (request: StubbedRequest) => Response;
};

/**
 * Builds the server state one test starts from.
 * @returns The default answers and an empty request log.
 */
function stepServer(): StepServer {
  return {
    requests: [],
    read: () => jsonResponse(200, successBody(STORED_PROFILE)),
    write: () => jsonResponse(200, successBody({ ...STORED_PROFILE, version: WRITTEN_VERSION })),
  };
}

/** Handles the step gives a test: what it reports and what it exposes to the rail. */
type StepHandles = {
  /** Reports one change of the selected skills. */
  onChange: ReturnType<typeof vi.fn<(skills: readonly DraftSkill[]) => void>>;
  /** Reports a committed profile version. */
  onCommitted: ReturnType<typeof vi.fn<() => void>>;
  /** Reports a refused commit. */
  onRefused: ReturnType<typeof vi.fn<() => void>>;
  /** Repeats the catalogue read after a failure. */
  onRetryCatalog: ReturnType<typeof vi.fn<() => void>>;
  /** The ref the rail's Continue calls, published by the step. */
  commitRef: { current: (() => void) | null };
};

/**
 * Installs one server and mounts the step inside the real providers.
 *
 * The step is mounted alone, so the rail's Continue is simulated by calling the published commit
 * operation, which is exactly the seam the rail itself uses.
 * @param server Server state the answers read and record into.
 * @param options Selected skills, error visibility and catalogue failure to render with.
 * @returns The spies, the commit ref and the server.
 */
function mountStep(
  server: StepServer = stepServer(),
  options: {
    skills?: readonly DraftSkill[];
    catalog?: readonly CatalogFixture[] | null;
    catalogFailure?: string | null;
    showErrors?: boolean;
  } = {},
): StepHandles {
  vi.stubGlobal("fetch", stubStepFetch(stepServerStubs(server)));
  const handles: StepHandles = {
    onChange: vi.fn<(skills: readonly DraftSkill[]) => void>(),
    onCommitted: vi.fn<() => void>(),
    onRefused: vi.fn<() => void>(),
    onRetryCatalog: vi.fn<() => void>(),
    commitRef: { current: null },
  };
  render(
    <AppProviders>
      <SessionProvider>
        <SkillsStep
          catalog={options.catalog === undefined ? CATALOG : options.catalog}
          catalogFailure={options.catalogFailure ?? null}
          commitRef={handles.commitRef}
          onChange={handles.onChange}
          onCommitted={handles.onCommitted}
          onRefused={handles.onRefused}
          onRetryCatalog={handles.onRetryCatalog}
          prefix="step-test"
          showErrors={options.showErrors ?? false}
          skills={options.skills ?? []}
          summaryRef={{ current: null }}
        />
      </SessionProvider>
    </AppProviders>,
  );
  return handles;
}

/**
 * Builds the answer table for one in-memory server.
 * @param server Mutable state the answers read and record into.
 * @returns The stub table for `stubStepFetch`.
 */
function stepServerStubs(server: StepServer): StepStub[] {
  return [
    {
      path: "/api/v1/auth/session",
      respond: () => jsonResponse(200, successBody(SESSION_VIEW)),
    },
    {
      path: PROFILE_PATH,
      method: "PUT",
      respond: (request) => {
        server.requests.push(request);
        return server.write(request);
      },
    },
    {
      path: PROFILE_PATH,
      respond: (request) => {
        server.requests.push(request);
        return server.read();
      },
    },
  ];
}

/**
 * Reads the search field once the session read and the profile read have settled.
 * @returns The combobox element.
 */
async function searchField(): Promise<HTMLInputElement> {
  const field = await screen.findByRole(
    "combobox",
    { name: "Find a skill to add" },
    { timeout: 5000 },
  );
  if (!(field instanceof HTMLInputElement)) {
    throw new Error("the search control is not an input");
  }
  return field;
}

/**
 * Types one query into the search field.
 * @param term Query to type.
 */
async function typeSearch(term: string): Promise<void> {
  fireEvent.change(await searchField(), { target: { value: term } });
}

/**
 * Reads the labels the result list currently offers.
 * @returns The option text, top to bottom.
 */
function optionLabels(): string[] {
  const list = screen.queryByRole("listbox", { name: "Reviewed skills to add" });
  if (list === null) {
    return [];
  }
  return within(list)
    .getAllByRole("option")
    .map((option) => option.querySelector("span")?.textContent ?? "");
}

/**
 * Waits until the profile read has answered `at` the stored version, or the failure is on screen.
 *
 * The step reads the profile as it mounts, so a test that commits before that read settles would be
 * asserting a version the step does not yet hold. Waiting for the read to finish keeps the test
 * about the commit rather than about a race.
 */
async function waitForProfileRead(server: StepServer): Promise<void> {
  await waitFor(() => {
    expect(server.requests.filter((entry) => entry.method === "GET")).toHaveLength(1);
  }, { timeout: 5000 });
  // The read has answered; the step's own render settles one microtask later.
  await screen.findByRole("combobox", { name: "Find a skill to add" }, { timeout: 5000 });
}

/**
 * Finds every request the server recorded for one method on the profile path.
 * @param server Server whose requests are read.
 * @param method Upper-case method.
 * @returns The matching requests.
 */
function profileCalls(server: StepServer, method: "GET" | "PUT"): StubbedRequest[] {
  return server.requests.filter((entry) => entry.url === PROFILE_PATH && entry.method === method);
}

afterEach(() => {
  vi.unstubAllGlobals();
  window.localStorage.clear();
  window.sessionStorage.clear();
});

describe("SkillsStep", () => {
  it("test_the_step_labels_every_level_self_reported_and_never_as_evidence", async () => {
    // Arrange
    mountStep(stepServer(), {
      skills: [{ skillId: "skill:typescript", level: "regular_use", references: [] }],
    });

    // Act
    const group = await screen.findByRole(
      "group",
      { name: "How have you used TypeScript?" },
      { timeout: 5000 },
    );
    const radios = within(group).getAllByRole("radio");
    const labelText = radios.map((radio) => radio.closest("div")?.textContent ?? "");

    // Assert: every option says whose answer it is, and the step states what the answer is not.
    expect(radios).toHaveLength(4);
    for (const text of labelText) {
      expect(text).toMatch(/^Self-reported: /);
    }
    const note = screen.getByText(/Every level here is self-reported/i);
    expect(note.textContent).toContain("not a score");
    expect(note.textContent).toContain("not an assessment");
    for (const radio of radios) {
      expect(radio.getAttribute("aria-describedby")).toContain(note.id);
    }
  });

  it("test_the_closed_level_vocabulary_offers_exactly_the_contract_levels", async () => {
    // Arrange
    mountStep(stepServer(), {
      skills: [{ skillId: "skill:sqlite", level: "basics", references: [] }],
    });

    // Act
    const group = await screen.findByRole(
      "group",
      { name: "How have you used SQLite?" },
      { timeout: 5000 },
    );
    const values = within(group)
      .getAllByRole("radio")
      .map((radio) => (radio as HTMLInputElement).value);

    // Assert: the four members of `SelfReportedLevel`, in the contract's order, and nothing else.
    expect(values).toEqual([...SELF_REPORTED_LEVELS]);
    expect(values).toEqual(["never", "basics", "project_use", "regular_use"]);
  });

  it("test_search_matches_a_catalogue_label_and_a_definition_case_insensitively", async () => {
    // Arrange
    mountStep();
    await searchField();

    // Act: a query that appears in a label only, in mixed case and with padding.
    await typeSearch("  TyPeS  ");

    // Assert: the label match is offered, and only that reviewed entry.
    expect(optionLabels()).toEqual(["TypeScript"]);

    // Act: a query that appears in a definition only.
    await typeSearch("WITHOUT A PERSON");

    // Assert: the definition match is offered rather than the label-only one.
    expect(optionLabels()).toEqual(["Automated testing"]);

    // Act: a query nothing reviewed matches.
    await typeSearch("kubernetes");

    // Assert: the list is empty, and the sentence says so instead of inventing an entry.
    expect(screen.queryByRole("listbox", { name: "Reviewed skills to add" })).toBeNull();
    const count = document.getElementById("step-test-skill-search-count");
    expect(count?.textContent).toContain("No reviewed skill matches “kubernetes”");
    expect(count?.textContent).toContain("Nothing was added or invented");
  });

  it("test_the_result_list_is_keyboard_operable_and_announced", async () => {
    // Arrange
    const handles = mountStep();
    const field = await searchField();

    // Assert: the control is a combobox that names the list and the count it is described by.
    expect(field.getAttribute("role")).toBe("combobox");
    expect(field.getAttribute("aria-controls")).toBe("step-test-skill-search-results");
    expect(field.getAttribute("aria-expanded")).toBe("true");
    expect(field.getAttribute("aria-autocomplete")).toBe("list");
    const count = document.getElementById("step-test-skill-search-count");
    expect(count?.getAttribute("aria-live")).toBe("polite");
    expect(count?.textContent).toContain("3 reviewed skills match");
    expect(field.getAttribute("aria-activedescendant")).toBeNull();

    // Act: one press of the down arrow.
    fireEvent.keyDown(field, { key: "ArrowDown" });

    // Assert: the first option is the active one, named from the field, and the list says so.
    const active = field.getAttribute("aria-activedescendant") ?? "";
    expect(active).toBe("step-test-skill-search-results-option-skill-typescript");
    const options = within(
      screen.getByRole("listbox", { name: "Reviewed skills to add" }),
    ).getAllByRole("option");
    expect(options[0]?.getAttribute("aria-selected")).toBe("true");
    expect(options[1]?.getAttribute("aria-selected")).toBe("false");

    // Act: Enter picks the active option, which adds it and empties the query.
    fireEvent.keyDown(field, { key: "Enter" });

    // Assert: one change with exactly that canonical skill and no level invented for it.
    expect(handles.onChange).toHaveBeenCalledTimes(1);
    expect(handles.onChange.mock.calls[0]?.[0]).toEqual([
      { skillId: "skill:typescript", level: null, references: [] },
    ]);
    expect((field as HTMLInputElement).value).toBe("");

    // Act: Escape closes the list and then clears the query.
    await typeSearch("test");
    fireEvent.keyDown(field, { key: "ArrowDown" });
    expect(field.getAttribute("aria-activedescendant")).not.toBeNull();
    fireEvent.keyDown(field, { key: "Escape" });

    // Assert: the list is closed and nothing is active, but the words the reader typed are kept.
    expect(field.getAttribute("aria-activedescendant")).toBeNull();
    expect(field.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("listbox", { name: "Reviewed skills to add" })).toBeNull();
    expect(field.value).toBe("test");

    // Act: an arrow key brings the matches back, so closing the list never strands the reader.
    fireEvent.keyDown(field, { key: "ArrowDown" });

    // Assert
    expect(field.getAttribute("aria-expanded")).toBe("true");
    expect(field.getAttribute("aria-activedescendant")).not.toBeNull();

    // Act: a second Escape on the closed list clears the query.
    fireEvent.keyDown(field, { key: "Escape" });
    fireEvent.keyDown(field, { key: "Escape" });

    // Assert: nothing was added by any of it, and the search is empty again.
    expect(field.value).toBe("");
    expect(handles.onChange).toHaveBeenCalledTimes(1);
  });

  it("test_an_already_selected_skill_cannot_be_added_twice", async () => {
    // Arrange: the profile already holds TypeScript, so a second copy could never be saved.
    const handles = mountStep(stepServer(), {
      skills: [{ skillId: "skill:typescript", level: "basics", references: [] }],
    });
    await searchField();

    // Act: search for the skill that is already chosen.
    await typeSearch("typescript");

    // Assert: nothing is offered to add, and the step says why rather than looking empty.
    expect(screen.queryByRole("listbox", { name: "Reviewed skills to add" })).toBeNull();
    const count = document.getElementById("step-test-skill-search-count");
    expect(count?.textContent).toContain("TypeScript is already on your list");
    expect(count?.textContent).toContain("Each skill appears once");

    // Act: pressing Enter with no option active must not add anything either.
    const field = await searchField();
    fireEvent.keyDown(field, { key: "ArrowDown" });
    fireEvent.keyDown(field, { key: "Enter" });

    // Assert: the refusal is a message, never a second entry with the same canonical skill.
    expect(handles.onChange).not.toHaveBeenCalled();
    expect(
      document.getElementById("step-test-skill-search-count")?.textContent,
    ).toContain("TypeScript is already on your list");
  });

  it("test_a_second_copy_of_a_chosen_skill_is_never_offered_as_an_option", async () => {
    // Arrange: the profile already holds TypeScript, and the catalogue still publishes it.
    const handles = mountStep(stepServer(), {
      skills: [{ skillId: "skill:typescript", level: "basics", references: [] }],
    });
    const field = await searchField();

    // Act: search for a term every entry matches, so the list is not short of options.
    fireEvent.change(field, { target: { value: "a" } });
    const options = within(
      screen.getByRole("listbox", { name: "Reviewed skills to add" }),
    ).getAllByRole("option");

    // Assert: the chosen skill is not among them, so its identifier cannot be handed over twice.
    expect(options.map((option) => option.textContent ?? "")).not.toEqual(
      expect.arrayContaining([expect.stringContaining("TypeScript")]),
    );
    const sqlite = options.find((option) => (option.textContent ?? "").startsWith("SQLite"));
    expect(sqlite).toBeDefined();

    // Act: add one of the entries that is offered, through the row itself.
    fireEvent.click(sqlite as HTMLElement);

    // Assert: one change, holding the chosen skill once and the new one once.
    expect(handles.onChange).toHaveBeenCalledTimes(1);
    const reported = handles.onChange.mock.calls[0]?.[0] ?? [];
    expect(reported.map((skill) => skill.skillId)).toEqual(["skill:typescript", "skill:sqlite"]);
    expect(reported.filter((skill) => skill.skillId === "skill:typescript")).toHaveLength(1);
  });

  it("test_the_step_reads_the_current_profile_version_before_a_save", async () => {
    // Arrange
    const server = stepServer();
    mountStep(server, {
      skills: [{ skillId: "skill:typescript", level: "project_use", references: [] }],
    });

    // Act
    await waitForProfileRead(server);

    // Assert: exactly one read, of the owner-scoped route and no other, before any write.
    const reads = profileCalls(server, "GET");
    expect(reads).toHaveLength(1);
    expect(server.requests.filter((entry) => entry.method === "PUT")).toEqual([]);
  });

  it("test_a_first_save_sends_a_null_expected_version", async () => {
    // Arrange: an owner who has never saved a profile answers the documented absence.
    const server = stepServer();
    server.read = () =>
      jsonResponse(404, failureBody("NOT_FOUND", "The requested record is not available."));
    const handles = mountStep(server, {
      skills: [{ skillId: "skill:sqlite", level: "never", references: [] }],
    });
    await waitForProfileRead(server);

    // Act: the rail's Continue calls the published commit operation.
    handles.commitRef.current?.();

    // Assert: the first save asserts no version, sends the chosen level and reports the commit.
    await waitFor(() => {
      expect(profileCalls(server, "PUT")).toHaveLength(1);
    }, { timeout: 5000 });
    const [write] = profileCalls(server, "PUT");
    expect(write?.body).toEqual({
      schema_version: 1,
      expected_version: null,
      skills: [
        {
          schema_version: 1,
          skill_id: "skill:sqlite",
          level: "never",
          experience_ids: [],
          note: null,
        },
      ],
    });
    expect(write?.headers.get("X-CSRF-Token")).toBe(SESSION_VIEW.csrf_token);
    await waitFor(() => {
      expect(handles.onCommitted).toHaveBeenCalledTimes(1);
    });
  });

  it("test_a_later_save_sends_the_version_it_read", async () => {
    // Arrange: the profile read returns version 7, so a save must assert exactly that.
    const server = stepServer();
    const handles = mountStep(server, {
      skills: [{ skillId: "skill:testing", level: "regular_use", references: [] }],
    });
    await waitForProfileRead(server);

    // Act
    handles.commitRef.current?.();

    // Assert: the asserted version is the one that was read, not the one the save answers with.
    await waitFor(() => {
      expect(profileCalls(server, "PUT")).toHaveLength(1);
    }, { timeout: 5000 });
    expect(profileCalls(server, "PUT")[0]?.body).toMatchObject({
      expected_version: STORED_PROFILE.version,
    });
    await waitFor(() => {
      expect(handles.onCommitted).toHaveBeenCalledTimes(1);
    });
  });

  it("test_a_409_keeps_the_edits_and_offers_a_re_read", async () => {
    // Arrange: the stored profile moved on since it was read.
    const server = stepServer();
    server.write = () =>
      jsonResponse(
        409,
        failureBody("STALE_VERSION", "The stored profile is at a newer version.", {
          details: { expected_version: STORED_PROFILE.version, stored_version: 8 },
        }),
      );
    const skills: readonly DraftSkill[] = [
      { skillId: "skill:typescript", level: "project_use", references: [] },
    ];
    const handles = mountStep(server, { skills });
    await waitForProfileRead(server);

    // Act
    handles.commitRef.current?.();

    // Assert: the refusal is explained, the rail stays put and every edit is untouched.
    const alert = await screen.findByRole("alert", {}, { timeout: 5000 });
    expect(alert.textContent).toContain("Your skill profile changed elsewhere");
    expect(alert.textContent).toContain("The stored profile is at a newer version.");
    expect(handles.onRefused).toHaveBeenCalledTimes(1);
    expect(handles.onCommitted).not.toHaveBeenCalled();
    expect(handles.onChange).not.toHaveBeenCalled();
    expect(
      (screen.getByRole("radio", { name: "Self-reported: used it in a project" }) as HTMLInputElement)
        .checked,
    ).toBe(true);
    const reread = screen.getByRole("button", { name: "Re-read the saved version" });
    expect(screen.queryByRole("button", { name: /^save/i })).toBeNull();

    // Act: the re-read is offered and performs a second read, with no write of its own.
    fireEvent.click(reread);

    // Assert: the step read the version again and wrote nothing.
    await waitFor(() => {
      expect(profileCalls(server, "GET")).toHaveLength(2);
    }, { timeout: 5000 });
    expect(profileCalls(server, "PUT")).toHaveLength(1);
    expect(handles.onCommitted).not.toHaveBeenCalled();
  });

  it("test_a_failed_save_does_not_advance_the_step", async () => {
    // Arrange: the write fails for a documented reason that is not a conflict.
    const server = stepServer();
    server.write = () =>
      jsonResponse(
        422,
        failureBody("UNKNOWN_REFERENCE", "The profile names a skill outside the reviewed catalogue."),
      );
    const handles = mountStep(server, {
      skills: [{ skillId: "skill:typescript", level: "basics", references: [] }],
    });
    await waitForProfileRead(server);

    // Act
    handles.commitRef.current?.();

    // Assert: the failure is reported, the rail is not told to advance, and the message is the
    // server's own sentence rather than one this step invented.
    const alert = await screen.findByRole("alert", {}, { timeout: 5000 });
    expect(alert.textContent).toContain("Your skill profile was not saved");
    expect(alert.textContent).toContain("The profile names a skill outside the reviewed catalogue.");
    expect(alert.textContent).toContain("Press Continue to send the same answers again.");
    expect(handles.onRefused).toHaveBeenCalledTimes(1);
    expect(handles.onCommitted).not.toHaveBeenCalled();
    // The level stays chosen, so the reader can send the same answers without retyping anything.
    expect(
      (screen.getByRole("radio", { name: "Self-reported: know the basics" }) as HTMLInputElement)
        .checked,
    ).toBe(true);
  });

  it("test_an_absent_profile_is_an_empty_state_not_an_error", async () => {
    // Arrange: an owner with no profile yet is the documented absence, not a failure.
    const server = stepServer();
    server.read = () =>
      jsonResponse(404, failureBody("NOT_FOUND", "The requested record is not available."));
    mountStep(server);

    // Act
    const empty = await screen.findByText(
      /No skill profile is saved for your account yet/i,
      {},
      { timeout: 5000 },
    );

    // Assert: the empty state is a statement, not an alert, and offers no retry of its own.
    expect(empty.closest("[role='alert']")).toBeNull();
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.queryByRole("button", { name: /read the saved version/i })).toBeNull();
  });

  it("test_an_unreadable_profile_is_a_failure_with_retry_that_blocks_the_save", async () => {
    // Arrange: a 500 is not an absence, so the version is unknown and a save must not guess.
    const server = stepServer();
    server.read = () =>
      jsonResponse(500, failureBody("INTERNAL", "An unexpected error occurred.", { retryable: true }));
    const handles = mountStep(server, {
      skills: [{ skillId: "skill:typescript", level: "basics", references: [] }],
    });
    const alert = await screen.findByRole("alert", {}, { timeout: 5000 });

    // Assert: the failure is stated with the read offered again, never as an empty profile.
    expect(alert.textContent).toContain("The saved skill profile could not be read");
    expect(alert.textContent).toContain("An unexpected error occurred.");
    expect(screen.queryByText(/No skill profile is saved for your account yet/i)).toBeNull();
    const retry = screen.getByRole("button", { name: "Read the saved version again" });
    expect(retry.tagName).toBe("BUTTON");

    // Act: Continue is pressed while the version is unknown.
    handles.commitRef.current?.();

    // Assert: nothing was written, the step refused, and it said why.
    expect(profileCalls(server, "PUT")).toEqual([]);
    await waitFor(() => {
      expect(handles.onRefused).toHaveBeenCalledTimes(1);
    });
    expect(handles.onCommitted).not.toHaveBeenCalled();
    const refusals = await screen.findAllByRole("alert");
    expect(
      refusals.some((entry) => entry.textContent?.includes("would not know which version")),
    ).toBe(true);
  });

  it("test_an_experience_reference_is_bounded_and_stays_device_local_with_its_reason", async () => {
    // Arrange
    const handles = mountStep(stepServer(), {
      skills: [{ skillId: "skill:typescript", level: "basics", references: [] }],
    });
    const field = await screen.findByLabelText(
      "Experience you would cite for TypeScript (optional)",
      {},
      { timeout: 5000 },
    );

    // Act: type a note longer than the draft's bound, in one field.
    const overlong = "a".repeat(REFERENCE_LIMIT + 40);
    fireEvent.change(field, { target: { value: overlong } });

    // Assert: the draft is handed a bounded reference, not the whole string.
    const reported = handles.onChange.mock.calls[0]?.[0] ?? [];
    expect(reported).toHaveLength(1);
    const [references] = [reported[0]?.references ?? []];
    expect(references).toHaveLength(1);
    expect(references[0]).toHaveLength(REFERENCE_LIMIT);
    expect((field as HTMLInputElement).maxLength).toBe(REFERENCE_LIMIT);

    // Assert: the step says in plain text why the note is not sent and where it is carried instead.
    const note = screen.getByText(/stays on this device with your draft/i);
    expect(note.textContent).toContain("not sent with your profile");
    expect(note.textContent).toContain("goal page");
    expect(note.textContent).toContain("experience you have already saved");
  });

  it("test_the_step_exposes_no_save_control_beside_the_rail_continue", async () => {
    // Arrange: every control the step renders, on a step holding an unanswered selection.
    mountStep(stepServer(), {
      skills: [{ skillId: "skill:typescript", level: null, references: [] }],
      showErrors: true,
    });
    await searchField();

    // Assert: no control anywhere in the step writes the profile, and none is named Save.
    const buttons = screen.getAllByRole("button").map((button) => button.textContent ?? "");
    expect(buttons.some((text) => /save|submit/i.test(text))).toBe(false);
    expect(screen.queryByRole("button", { name: /^save/i })).toBeNull();
    // Continue belongs to the rail, not to this step, so the step renders no commit control at all.
    expect(screen.queryByRole("button", { name: /^continue$/i })).toBeNull();
    // The only actions it does expose are per-skill ones: a commit control is the rail's, not this
    // step's, and a restore or save button here would be a second way to write the profile.
    expect(buttons).toEqual(["Remove TypeScript"]);
  });

  it("test_the_step_renders_no_evidence_or_demonstrated_competency_claim", async () => {
    // Arrange: a fully answered step, so every sentence and every label is on screen.
    const server = stepServer();
    const handles = mountStep(server, {
      skills: [{ skillId: "skill:typescript", level: "regular_use", references: ["a feature"] }],
      showErrors: true,
    });
    await waitForProfileRead(server);

    // Act
    const text = document.body.textContent ?? "";

    // Assert: no surface of the step turns the self-report into evidence or a competence.
    for (const word of ["verified", "demonstrated", "mastered", "evidence", "proficient"]) {
      expect(text.toLowerCase()).not.toContain(word);
    }

    // Act: the step commits the profile.
    handles.commitRef.current?.();
    await waitFor(() => {
      expect(profileCalls(server, "PUT")).toHaveLength(1);
    }, { timeout: 5000 });

    // Assert: the stored skill carries the level and no claim beside it — no experience identifier is
    // invented for the note the learner typed, and no note is turned into a statement of competence.
    expect(profileCalls(server, "PUT")[0]?.body).toEqual({
      schema_version: 1,
      expected_version: STORED_PROFILE.version,
      skills: [
        {
          schema_version: 1,
          skill_id: "skill:typescript",
          level: "regular_use",
          experience_ids: [],
          note: null,
        },
      ],
    });
  });
});
